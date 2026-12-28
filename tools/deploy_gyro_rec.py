#!/usr/bin/env python3
"""Build, pure-RAM inject, inspect, or cleanly stop standalone a7r3_gyro_rec.so on A7R3 FW 3.10."""
from __future__ import annotations

import argparse
import os
import shlex
import shutil
import struct
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC_C = ROOT / "src" / "gyro_rec" / "a7r3_gyro_rec.c"
OUT_SO = ROOT / "build" / "a7r3_gyro_rec.so"


def win_to_wsl(p: Path) -> str:
    r = p.resolve()
    return f"/mnt/{r.drive.rstrip(':').lower()}{r.as_posix().split(':', 1)[1]}"


def resolve_ext_dir(cli_val: str | None) -> Path:
    val = cli_val or os.environ.get("A7R3_EXT_MENU_DIR", "")
    if not val:
        raise RuntimeError("Set A7R3_EXT_MENU_DIR or pass --ext-menu-dir pointing to a7r3-ram-extension-menu")
    p = Path(val).resolve()
    if not (p / "tools" / "deploy_ram.py").is_file():
        raise RuntimeError(f"a7r3-ram-extension-menu not found at {p}")
    return p


def do_build(ext_dir: Path, fw_lib_dir: Path, wsl_distro: str) -> int:
    sys_c = ext_dir / "src" / "core" / "a7r3_sys.c"
    core_inc = ext_dir / "src" / "core"
    for lib in ("libc-2.11.2.so", "libdl-2.11.2.so", "libpthread-2.11.2.so"):
        if not (fw_lib_dir / lib).is_file():
            print(f"[!] Missing {lib} in {fw_lib_dir}", file=sys.stderr)
            return 1
    OUT_SO.parent.mkdir(parents=True, exist_ok=True)
    use_wsl = sys.platform == "win32" and shutil.which("clang") is None
    fmt = win_to_wsl if use_wsl else lambda p: str(p.resolve())
    cmd = [
        "clang", "--target=arm-linux-gnueabi", "-march=armv7-a", "-mfloat-abi=soft",
        "-shared", "-fPIC", "-O2", "-fuse-ld=lld", "-nostdlib", "-ffreestanding",
        "-fno-builtin", "-fno-exceptions", "-fno-unwind-tables", "-fno-asynchronous-unwind-tables",
        "-fvisibility=hidden", "-Wall", "-Wextra", "-Werror",
        "-Wl,-z,now", "-Wl,-Bsymbolic", "-Wl,-z,nocombreloc",
        f"-I{fmt(core_inc)}",
        f"-L{fmt(fw_lib_dir)}", "-Wl,--no-as-needed",
        "-l:libc-2.11.2.so", "-l:libdl-2.11.2.so", "-l:libpthread-2.11.2.so",
        "-o", fmt(OUT_SO), fmt(sys_c), fmt(SRC_C),
    ]
    env = os.environ.copy()
    if use_wsl:
        env["WSL_UTF8"] = "1"
        full = ["wsl", "-d", wsl_distro, "--", "bash", "-lc", " ".join(shlex.quote(x) for x in cmd)]
    else:
        full = cmd
    res = subprocess.run(full, text=True, encoding="utf-8", errors="replace", capture_output=True, env=env)
    if res.returncode != 0:
        print(res.stdout, end="")
        print(res.stderr, end="", file=sys.stderr)
        return res.returncode
    print(f"[+] Built {OUT_SO} ({OUT_SO.stat().st_size} bytes)")
    return 0


def _open_cam(ext_dir: Path):
    sys.path.insert(0, str(ext_dir / "tools"))
    import deploy_ram as dr  # type: ignore
    dr.require_usb_runtime()
    return dr


def do_inject(ext_dir: Path) -> int:
    if not OUT_SO.is_file():
        print(f"[!] Missing {OUT_SO}. Run --build first.", file=sys.stderr)
        return 1
    dr = _open_cam(ext_dir)
    from ram_loader.build_ram_tools import (  # type: ignore
        build_dlopen_stub_bytes,
        build_remote_dlopen_elf,
        build_remote_svc_elf,
    )

    so_bytes = dr.validate_arm32_shared_elf(OUT_SO)
    with dr.open_usb_drivers() as drv:
        dev = dr.ensure_service_terminal(drv, force=False)
        bk = dr.SenserPlatformBackend(dr.SonySenserCamera(dev))
        sh = lambda c, timeout=20: dr.shell_command(dev, c, timeout=timeout)

        sh("echo -n 'keepalive' > /sys/power/wake_lock 2>/dev/null || true")
        dr.check_tmpbt_space(sh, len(so_bytes) + 65536)
        sh("/bin/busybox touch /tmp_bt/gyro_rec_quit; /bin/busybox sleep 1; "
           "/bin/busybox rm -f /tmp_bt/gyro_rec_quit /tmp_bt/gyro_rec_off /tmp_bt/gyro_rec.log", 15)

        pid = dr.get_verified_im_pid(sh, force=False)
        maps = sh(f"/bin/busybox cat /proc/{pid}/maps", 15)
        libc_base = dr.parse_map_rx_base(maps, "/libc-2.11.2.so")
        libdl_base = dr.parse_map_rx_base(maps, "/libdl-2.11.2.so")
        if not libc_base or not libdl_base:
            raise RuntimeError("Missing libc-2.11.2.so or libdl-2.11.2.so in im.elf maps")

        target_so = next((f"/tmp_bt/gyro_rec_{i}.so" for i in range(1, 32) if f"/tmp_bt/gyro_rec_{i}.so" not in maps), None)
        if target_so is None:
            raise RuntimeError("No free /tmp_bt/gyro_rec_*.so slots left; reboot camera.")

        reader, writer = "/tmp_bt/grec_show_hex", "/tmp_bt/grec_mem_writer"
        dr.upload_tmpbt(bk, sh, reader, dr.build_show_hex_elf(source_path=f"/proc/{pid}/mem", max_bytes=256), executable=True)
        dr.upload_tmpbt(bk, sh, writer, dr.build_mem_writer_elf(pid=pid), executable=True)
        dr.upload_tmpbt(bk, sh, target_so, so_bytes, executable=True)
        sh(": > /tmp_bt/gyro_rec_arm", 10)

        svc_addr = libc_base + dr.LIBC_SVC_OFF
        mmap_elf = build_remote_svc_elf(pid, svc_addr, 192, (0, 0x10000, 7, 0x22, 0xFFFFFFFF, 0))
        dr.upload_tmpbt(bk, sh, "/tmp_bt/grec_mmap", mmap_elf, executable=True)
        alloc_base = dr.parse_syscall_result(sh("/tmp_bt/grec_mmap; echo SVC_RC_$?"))
        if alloc_base == 0 or (alloc_base & 0xFFF) != 0 or alloc_base >= 0xBF000000:
            raise RuntimeError(f"Remote mmap2 failed: {alloc_base:#010x}")

        try:
            stub_blob, _, res_addr, trap_addr = build_dlopen_stub_bytes(
                alloc_base, libdl_base + dr.LIBDL_DLOPEN_OFF, libdl_base + dr.LIBDL_DLERROR_OFF, target_so
            )
            dr.upload_tmpbt(bk, sh, "/tmp_bt/grec_stub.bin", stub_blob)
            if "WR_0" not in sh(f"{writer} 0x{alloc_base:x} /tmp_bt/grec_stub.bin; echo WR_$?"):
                raise RuntimeError("mem_writer failed")
            cflush_elf = build_remote_svc_elf(pid, svc_addr, 0xF0002, (alloc_base, alloc_base + 0x1000, 0))
            dr.upload_tmpbt(bk, sh, "/tmp_bt/grec_cflush", cflush_elf, executable=True)
            dr.parse_syscall_result(sh("/tmp_bt/grec_cflush; echo SVC_RC_$?"))
            dl_elf = build_remote_dlopen_elf(pid, alloc_base, alloc_base + 0xF800, trap_addr)
            dr.upload_tmpbt(bk, sh, "/tmp_bt/grec_dlopen", dl_elf, executable=True)
            dl_out = sh("/tmp_bt/grec_dlopen; echo DL_RC_$?", timeout=20)
            if "DL_RC_0" not in dl_out:
                raise RuntimeError(f"remote_dlopen failed: {dl_out!r}")
            handle, _ = struct.unpack("<II", dr.read_mem_bytes(sh, reader, res_addr, 8))
            print(f"[+] Pure-RAM injected {target_so} into im.elf (PID={pid}) -> handle={handle:#08x}")
            if handle == 0:
                raise RuntimeError("dlopen returned NULL")
        finally:
            try:
                munmap_elf = build_remote_svc_elf(pid, svc_addr, 91, (alloc_base, 0x10000))
                dr.upload_tmpbt(bk, sh, "/tmp_bt/grec_munmap", munmap_elf, executable=True)
                dr.parse_syscall_result(sh("/tmp_bt/grec_munmap; echo SVC_RC_$?"))
            except Exception:
                pass
            sh("/bin/busybox rm -f /tmp_bt/grec_show_hex /tmp_bt/grec_mem_writer /tmp_bt/grec_mmap "
               "/tmp_bt/grec_stub.bin /tmp_bt/grec_cflush /tmp_bt/grec_dlopen /tmp_bt/grec_munmap", 10)

        time.sleep(0.8)
        print(sh("/bin/busybox cat /tmp_bt/gyro_rec.log 2>/dev/null || echo '(no log yet)'", 10).strip())
    return 0


def do_status(ext_dir: Path) -> int:
    dr = _open_cam(ext_dir)
    with dr.open_usb_drivers() as drv:
        dev = dr.ensure_service_terminal(drv, force=False)
        sh = lambda c, timeout=15: dr.shell_command(dev, c, timeout=timeout)
        print(sh("/bin/busybox cat /tmp_bt/gyro_rec.log 2>/dev/null || echo '(no log)'", 10).strip())
    return 0


def do_stop(ext_dir: Path) -> int:
    dr = _open_cam(ext_dir)
    with dr.open_usb_drivers() as drv:
        dev = dr.ensure_service_terminal(drv, force=False)
        sh = lambda c, timeout=15: dr.shell_command(dev, c, timeout=timeout)
        sh("/bin/busybox touch /tmp_bt/gyro_rec_quit; /bin/busybox sleep 1", 10)
        print(sh("/bin/busybox cat /tmp_bt/gyro_rec.log 2>/dev/null || true", 10).strip())
        sh("/bin/busybox rm -f /tmp_bt/gyro_rec_arm /tmp_bt/gyro_rec_quit", 10)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--ext-menu-dir", default=None, help="Path to a7r3-ram-extension-menu (or env A7R3_EXT_MENU_DIR)")
    ap.add_argument("--fw-lib-dir", default=None, help="Path to extracted FW 3.10 /lib (or env A7R3_FW_LIB_DIR)")
    ap.add_argument("--wsl-distro", default="Ubuntu-24.04")
    ap.add_argument("--build", action="store_true")
    ap.add_argument("--inject", action="store_true")
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--stop", action="store_true")
    args = ap.parse_args()

    ext_dir = resolve_ext_dir(args.ext_menu_dir)
    if args.build:
        fw_val = args.fw_lib_dir or os.environ.get("A7R3_FW_LIB_DIR", "")
        if not fw_val:
            raise RuntimeError("Set A7R3_FW_LIB_DIR or pass --fw-lib-dir")
        return do_build(ext_dir, Path(fw_val).resolve(), args.wsl_distro)
    if args.inject:
        return do_inject(ext_dir)
    if args.status:
        return do_status(ext_dir)
    if args.stop:
        return do_stop(ext_dir)
    ap.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
