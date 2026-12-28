#!/usr/bin/env python3
"""Strictly read-only exFAT reader for Sony A7R3 /dev/mmca1 over USB Service Terminal."""
from __future__ import annotations

import argparse
import os
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def load_deploy_ram(cli_dir: str | None):
    val = cli_dir or os.environ.get("A7R3_EXT_MENU_DIR", "")
    if not val:
        raise RuntimeError("Set A7R3_EXT_MENU_DIR or pass --ext-menu-dir pointing to a7r3-ram-extension-menu")
    sys.path.insert(0, str(Path(val).resolve() / "tools"))
    import deploy_ram as dr  # type: ignore
    return dr


class CameraBlockDevRO:
    def __init__(self, dr, dev, backend, devpath: str = "/dev/mmca1"):
        self.dr = dr
        self.dev = dev
        self.backend = backend
        self.devpath = devpath
        self.sh = lambda cmd, timeout=30: dr.shell_command(dev, cmd, timeout=timeout)

    def read_bytes(self, offset: int, size: int) -> bytes:
        assert offset % 512 == 0
        count_sec = (size + 511) // 512
        bs = 4096 if (offset % 4096 == 0 and count_sec >= 8) else 512
        skip = offset // bs
        cnt = (size + bs - 1) // bs
        tmp = "/tmp_bt/_sdro.bin"
        self.sh(f"/bin/busybox dd if={self.devpath} of={tmp} bs={bs} skip={skip} count={cnt} 2>/dev/null", timeout=30)
        raw = self.dr.read_camera_file_verified(self.backend, self.sh, tmp)
        self.sh(f"/bin/busybox rm -f {tmp}", timeout=10)
        if len(raw) < size:
            raise RuntimeError(f"Short read at off={offset}: got {len(raw)} < {size}")
        return raw[:size]


class ExFatRO:
    def __init__(self, bdev: CameraBlockDevRO):
        self.bdev = bdev
        bs = bdev.read_bytes(0, 512)
        if bs[3:11] != b"EXFAT   ":
            raise RuntimeError(f"Not exFAT: {bs[3:11]!r}")
        self.fat_offset_sec = struct.unpack_from("<I", bs, 80)[0]
        self.cluster_heap_sec = struct.unpack_from("<I", bs, 88)[0]
        self.root_cluster = struct.unpack_from("<I", bs, 96)[0]
        self.sec_size = 1 << bs[108]
        self.spc = 1 << bs[109]
        self.cluster_size = self.sec_size * self.spc
        self._fat_cache: dict[int, bytes] = {}
        print(f"[+] exFAT: sec={self.sec_size}, cluster={self.cluster_size // 1024} KiB, root_cl={self.root_cluster}")

    def cluster_offset(self, cl: int) -> int:
        return (self.cluster_heap_sec + (cl - 2) * self.spc) * self.sec_size

    def next_cluster(self, cl: int) -> int:
        byte_off = cl * 4
        page = byte_off // 65536
        if page not in self._fat_cache:
            off = self.fat_offset_sec * self.sec_size + page * 65536
            self._fat_cache[page] = self.bdev.read_bytes(off, 65536)
        return struct.unpack_from("<I", self._fat_cache[page], byte_off % 65536)[0]

    def list_dir(self, first_cl: int, max_clusters: int = 8) -> list[dict]:
        raw = bytearray()
        cl = first_cl
        for _ in range(max_clusters):
            if not (2 <= cl < 0xFFFFFFF8):
                break
            raw.extend(self.bdev.read_bytes(self.cluster_offset(cl), self.cluster_size))
            cl = self.next_cluster(cl)
        entries = []
        i, n = 0, len(raw)
        while i + 32 <= n:
            etype = raw[i]
            if etype == 0x00:
                break
            if etype == 0x85:
                sec_cnt = raw[i + 1]
                attrs = struct.unpack_from("<H", raw, i + 4)[0]
                mtime = struct.unpack_from("<I", raw, i + 12)[0]
                if i + 32 * (1 + sec_cnt) <= n and raw[i + 32] == 0xC0:
                    flags = raw[i + 32 + 1]
                    name_len = raw[i + 32 + 3]
                    valid_len = struct.unpack_from("<Q", raw, i + 32 + 8)[0]
                    first_c = struct.unpack_from("<I", raw, i + 32 + 20)[0]
                    data_len = struct.unpack_from("<Q", raw, i + 32 + 24)[0]
                    name_bytes = bytearray()
                    for k in range(2, 1 + sec_cnt):
                        off = i + 32 * k
                        if raw[off] == 0xC1:
                            name_bytes.extend(raw[off + 2 : off + 32])
                    name = name_bytes[: name_len * 2].decode("utf-16le", errors="replace")
                    yr = ((mtime >> 25) & 0x7F) + 1980
                    mo = (mtime >> 21) & 0xF
                    dy = (mtime >> 16) & 0x1F
                    hr = (mtime >> 11) & 0x1F
                    mi = (mtime >> 5) & 0x3F
                    sc = (mtime & 0x1F) * 2
                    entries.append({
                        "name": name,
                        "is_dir": bool(attrs & 0x10),
                        "size": data_len or valid_len,
                        "cluster": first_c,
                        "no_fat_chain": bool(flags & 0x02),
                        "mtime": f"{yr:04d}-{mo:02d}-{dy:02d} {hr:02d}:{mi:02d}:{sc:02d}",
                    })
                i += 32 * (1 + sec_cnt)
            else:
                i += 32
        return entries

    def resolve(self, path_parts: list[str]) -> dict | None:
        cl, cur = self.root_cluster, None
        for part in path_parts:
            hit = next((x for x in self.list_dir(cl) if x["name"].upper() == part.upper()), None)
            if not hit:
                return None
            cur, cl = hit, hit["cluster"]
        return cur

    def stream_file(self, entry: dict, out_path: Path, chunk_bytes: int = 4 * 1024 * 1024) -> None:
        size = entry["size"]
        cl = entry["cluster"]
        rem_cl = (size + self.cluster_size - 1) // self.cluster_size
        runs: list[tuple[int, int]] = []
        if entry["no_fat_chain"]:
            runs.append((cl, rem_cl))
        else:
            cur_cl = cl
            for _ in range(rem_cl):
                if runs and runs[-1][0] + runs[-1][1] == cur_cl:
                    runs[-1] = (runs[-1][0], runs[-1][1] + 1)
                else:
                    runs.append((cur_cl, 1))
                cur_cl = self.next_cluster(cur_cl)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        written = 0
        with out_path.open("wb") as f:
            for start_cl, cnt_cl in runs:
                run_off = self.cluster_offset(start_cl)
                run_bytes = cnt_cl * self.cluster_size
                pos = 0
                while pos < run_bytes and written < size:
                    take = min(chunk_bytes, run_bytes - pos, size - written)
                    read_len = ((take + 4095) // 4096) * 4096
                    raw = self.bdev.read_bytes(run_off + pos, read_len)
                    f.write(raw[:take])
                    pos += take
                    written += take
                    print(f"    {written / (1024*1024):6.2f} / {size / (1024*1024):.2f} MiB ({100*written/size:5.1f}%)", flush=True)
        print(f"[+] Done: {out_path} ({written} bytes)")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--ext-menu-dir", default=None, help="Path to a7r3-ram-extension-menu (or env A7R3_EXT_MENU_DIR)")
    ap.add_argument("--list", default="PRIVATE/M4ROOT/CLIP")
    ap.add_argument("--pull", help="Pull specific file path e.g. GYRO/C0009.GCSV")
    ap.add_argument("--out", help="Destination local path")
    args = ap.parse_args()

    dr = load_deploy_ram(args.ext_menu_dir)
    dr.require_usb_runtime()
    with dr.open_usb_drivers() as drv:
        dev = dr.ensure_service_terminal(drv, force=False)
        bk = dr.SenserPlatformBackend(dr.SonySenserCamera(dev))
        fs = ExFatRO(CameraBlockDevRO(dr, dev, bk))
        if args.pull:
            parts = [p for p in args.pull.replace("\\", "/").split("/") if p]
            ent = fs.resolve(parts)
            if not ent:
                print(f"[!] Not found: {args.pull}", file=sys.stderr)
                return 2
            fs.stream_file(ent, Path(args.out) if args.out else (ROOT / "build" / ent["name"]))
            return 0
        parts = [p for p in args.list.replace("\\", "/").split("/") if p]
        items = fs.list_dir(fs.root_cluster) if not parts else fs.list_dir((fs.resolve(parts) or {"cluster": 0})["cluster"])
        for it in sorted(items, key=lambda x: x["mtime"]):
            print(f"  {'DIR ' if it['is_dir'] else 'FILE'} {it['mtime']}  {it['size']:12d}  {it['name']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
