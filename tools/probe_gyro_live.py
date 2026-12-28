#!/usr/bin/env python3
"""Build, arm, and fetch the standalone read-only A7R3 /dev/mem 60 Hz gyro calibration probe."""
from __future__ import annotations

import argparse
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC_C = ROOT / "src" / "gyro_probe" / "gyro_mem_probe.c"
OUT_ELF = ROOT / "build" / "gyro_mem_probe"
OUT_LOG = ROOT / "build" / "gyro_live_capture.txt"


def win_to_wsl(p: Path) -> str:
    r = p.resolve()
    return f"/mnt/{r.drive.rstrip(':').lower()}{r.as_posix().split(':', 1)[1]}"


def resolve_ext_tools(cli_dir: str | None) -> Path:
    val = cli_dir or os.environ.get("A7R3_EXT_MENU_DIR", "")
    if not val:
        raise RuntimeError("Set A7R3_EXT_MENU_DIR or pass --ext-menu-dir pointing to a7r3-ram-extension-menu")
    tools = Path(val) / "tools"
    if not (tools / "deploy_ram.py").is_file():
        raise RuntimeError(f"deploy_ram.py not found under {tools}")
    return tools


def build_probe_elf(wsl_distro: str = "Ubuntu-24.04") -> int:
    OUT_ELF.parent.mkdir(parents=True, exist_ok=True)
    use_wsl = sys.platform == "win32" and shutil.which("clang") is None
    fmt = win_to_wsl if use_wsl else lambda p: str(p.resolve())
    cmd = [
        "clang", "--target=arm-linux-gnueabi", "-march=armv7-a", "-mfloat-abi=soft",
        "-O2", "-static", "-nostdlib", "-ffreestanding", "-fno-builtin",
        "-fno-exceptions", "-fno-unwind-tables", "-fno-asynchronous-unwind-tables",
        "-fuse-ld=lld", "-Wall", "-Wextra", "-Werror", "-Wl,-e,_start",
        "-o", fmt(OUT_ELF), fmt(SRC_C),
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
    print(f"[+] Built standalone read-only probe: {OUT_ELF} ({OUT_ELF.stat().st_size} bytes)")
    return 0


def analyze_output(text: str) -> None:
    csv_rows: list[list[int]] = []
    for line in text.splitlines():
        if line.startswith("R,"):
            try:
                csv_rows.append([int(x) for x in line.split(",")[1:]])
            except ValueError:
                pass
    if not csv_rows:
        print("No R, CSV rows found.")
        return
    t0, t1 = csv_rows[0][0], csv_rows[-1][0]
    span_s = max((t1 - t0) / 1e6, 1e-6)
    hz = (len(csv_rows) - 1) / span_s if len(csv_rows) > 1 else 0.0
    print(f"\nRing CSV samples: {len(csv_rows)} | span={span_s:.3f}s | effective rate={hz:.2f} Hz")
    for idx, name in [(2, "gx (Pitch)"), (3, "gy (Yaw)"), (4, "gz (Roll)"), (15, "ax"), (16, "ay"), (17, "az")]:
        vs = [r[idx] for r in csv_rows]
        print(f"  {name:<12s}: min={min(vs):7d}  max={max(vs):7d}  span={max(vs)-min(vs):7d}")


def arm_live_capture(ext_dir: str | None) -> int:
    if not OUT_ELF.is_file():
        print(f"[!] Missing {OUT_ELF}. Run --build-only first.", file=sys.stderr)
        return 1
    sys.path.insert(0, str(resolve_ext_tools(ext_dir)))
    import deploy_ram as dr  # type: ignore

    dr.require_usb_runtime()
    data = OUT_ELF.read_bytes()
    with dr.open_usb_drivers() as driver:
        dev = dr.ensure_service_terminal(driver, force=False)
        backend = dr.SenserPlatformBackend(dr.SonySenserCamera(dev))
        sh = lambda cmd, timeout=15: dr.shell_command(dev, cmd, timeout=timeout)
        dr.check_tmpbt_space(sh, len(data) + 65536)
        remote = "/tmp_bt/gyro_mem_probe"
        dr.upload_tmpbt(backend, sh, remote, data, executable=True)
        sh("echo -n 'keepalive' > /sys/power/wake_lock 2>/dev/null || true")
        out = sh(
            f"/bin/busybox rm -f /tmp_bt/gyro_live.txt; "
            f"({remote} > /tmp_bt/gyro_live.txt 2>&1; /bin/busybox rm -f {remote}) </dev/null >/dev/null 2>&1 & "
            f"/bin/busybox sleep 1; /bin/busybox cat /tmp_bt/gyro_live.txt 2>/dev/null || true",
            timeout=15.0,
        )
        print("[+] Background probe armed:", out.strip())
    return 0


def fetch_live_capture(ext_dir: str | None) -> int:
    sys.path.insert(0, str(resolve_ext_tools(ext_dir)))
    import deploy_ram as dr  # type: ignore

    dr.require_usb_runtime()
    with dr.open_usb_drivers() as driver:
        dev = dr.ensure_service_terminal(driver, force=False)
        backend = dr.SenserPlatformBackend(dr.SonySenserCamera(dev))
        sh = lambda cmd, timeout=15: dr.shell_command(dev, cmd, timeout=timeout)
        raw = dr.read_camera_file_verified(backend, sh, "/tmp_bt/gyro_live.txt")
        sh("/bin/busybox rm -f /tmp_bt/gyro_live.txt /tmp_bt/gyro_mem_probe")
    text = raw.decode("utf-8", errors="replace")
    OUT_LOG.parent.mkdir(parents=True, exist_ok=True)
    OUT_LOG.write_text(text, encoding="utf-8")
    print(f"[+] Fetched {len(raw)} bytes -> {OUT_LOG}")
    analyze_output(text)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--ext-menu-dir", default=None, help="Path to a7r3-ram-extension-menu repo (or env A7R3_EXT_MENU_DIR)")
    ap.add_argument("--wsl-distro", default="Ubuntu-24.04")
    ap.add_argument("--build-only", action="store_true")
    ap.add_argument("--arm-live", action="store_true")
    ap.add_argument("--fetch-live", action="store_true")
    args = ap.parse_args()
    if args.build_only:
        return build_probe_elf(args.wsl_distro)
    if args.arm_live:
        return arm_live_capture(args.ext_menu_dir)
    if args.fetch_live:
        return fetch_live_capture(args.ext_menu_dir)
    ap.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
