#!/usr/bin/env python3
"""Phase 0 Calibration Suite (Experiments A, B, C) for Sony A7R3 Gyroflow v2.0.

Zero Flash writes, strictly read-only /dev/mem pread64 probe in /tmp_bt.

Usage:
  # 1. Build ARMv7 freestanding probe binary offline
  python tools/run_phase0_cal.py build

  # 2. Experiment B: Measure true hardware update rate (2 s @ ~1 kHz, camera plugged in)
  E:\\cs\\a7r3\\.venv\\Scripts\\python.exe tools\\run_phase0_cal.py exp-b

  # 3. Experiment C (IBIS OFF or IBIS ON) / Experiment A (zoom sweep):
  #    Arms 20 s capture in /tmp_bt (waits for USB unplug + live-view active)
  E:\\cs\\a7r3\\.venv\\Scripts\\python.exe tools\\run_phase0_cal.py arm --tag exp_c_ibis_off --seconds 20
  #    -> Unplug USB, perform motion / zoom sweep, replug USB, then fetch & analyze:
  E:\\cs\\a7r3\\.venv\\Scripts\\python.exe tools\\run_phase0_cal.py fetch --tag exp_c_ibis_off

  # 4. Offline re-analysis of any saved CSV capture
  python tools/run_phase0_cal.py analyze build/phase0_exp_c_ibis_off.txt
"""
from __future__ import annotations

import argparse
import math
import os
import shlex
import shutil
import statistics
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC_C = ROOT / "src" / "gyro_probe" / "gyro_phase0_probe.c"
OUT_ELF = ROOT / "build" / "gyro_phase0_probe"
REMOTE_ELF = "/tmp_bt/gyro_phase0_probe"
REMOTE_OUT = "/tmp_bt/phase0_out.txt"


def win_to_wsl(p: Path) -> str:
    r = p.resolve()
    return f"/mnt/{r.drive.rstrip(':').lower()}{r.as_posix().split(':', 1)[1]}"


def find_clang() -> tuple[list[str], bool]:
    """Return (compiler_prefix, uses_wsl)."""
    for cand in (
        shutil.which("clang"),
        r"C:\Program Files\LLVM\bin\clang.exe",
        r"C:\Program Files (x86)\LLVM\bin\clang.exe",
    ):
        if cand and Path(cand).is_file():
            return ([str(cand)], False)
    return (["clang"], True)


def build_probe(wsl_distro: str = "Ubuntu-24.04") -> int:
    OUT_ELF.parent.mkdir(parents=True, exist_ok=True)
    clang_cmd, use_wsl = find_clang()
    fmt = win_to_wsl if use_wsl else lambda p: str(p.resolve())
    cmd = clang_cmd + [
        "--target=arm-linux-gnueabi",
        "-march=armv7-a",
        "-mfloat-abi=soft",
        "-O2",
        "-static",
        "-nostdlib",
        "-ffreestanding",
        "-fno-builtin",
        "-fno-exceptions",
        "-fno-unwind-tables",
        "-fno-asynchronous-unwind-tables",
        "-fuse-ld=lld",
        "-Wall",
        "-Wextra",
        "-Werror",
        "-Wl,-e,_start",
        "-o",
        fmt(OUT_ELF),
        fmt(SRC_C),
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

    # Check for forbidden libgcc division helpers
    readelf = Path(clang_cmd[0]).with_name("llvm-readelf.exe") if not use_wsl else Path("llvm-readelf")
    chk = [str(readelf), "-h", "-s", fmt(OUT_ELF)]
    if use_wsl:
        chk = ["wsl", "-d", wsl_distro, "--", "bash", "-lc", " ".join(shlex.quote(x) for x in chk)]
    r2 = subprocess.run(chk, text=True, encoding="utf-8", errors="replace", capture_output=True, env=env)
    for bad in ("__aeabi_uidiv", "__aeabi_idiv", "__aeabi_uldivmod", "__aeabi_ldivmod"):
        if bad in r2.stdout:
            print(f"[!] ERROR: forbidden libgcc helper {bad} found!", file=sys.stderr)
            return 2

    print(f"[+] Built Phase 0 pread64 probe: {OUT_ELF} ({OUT_ELF.stat().st_size} bytes)")
    return 0


def pearson_r(xs: list[float], ys: list[float]) -> tuple[float, float]:
    """Return (pearson_r, slope dy/dx)."""
    n = len(xs)
    if n < 5:
        return (0.0, 0.0)
    mx = sum(xs) / n
    my = sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    syy = sum((y - my) ** 2 for y in ys)
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    if sxx <= 1e-12 or syy <= 1e-12:
        return (0.0, 0.0)
    return (sxy / math.sqrt(sxx * syy), sxy / sxx)


def analyze_capture(text: str) -> None:
    print("\n================ Phase 0 Calibration Analysis ================")
    for line in text.splitlines():
        if line.startswith(("PHASE0_", "RATE_SUMMARY", "WIDX_EDGE")):
            print(" ", line)

    rows: list[list[int]] = []
    for line in text.splitlines():
        if line.startswith("R,"):
            parts = line.split(",")[1:]
            try:
                rows.append([int(x) for x in parts])
            except ValueError:
                pass

    if not rows:
        return

    t0, t1 = rows[0][0], rows[-1][0]
    span_s = max((t1 - t0) / 1e6, 1e-6)
    hz = (len(rows) - 1) / span_s if len(rows) > 1 else 0.0
    ibis_vals = sorted({r[13] for r in rows})
    fl_vals = [r[12] / 10.0 for r in rows]
    print(f"\nSamples: {len(rows)} | span={span_s:.3f}s | effective_hz={hz:.2f} Hz | ibis={ibis_vals}")
    print(f"Focal length range: {min(fl_vals):.1f} mm .. {max(fl_vals):.1f} mm (unique steps: {len(set(fl_vals))})")

    # Check widx continuity
    gaps = 0
    for a, b in zip(rows, rows[1:]):
        if ((b[1] - a[1]) & 0xF) != 1:
            gaps += 1
    print(f"Ring widx gaps: {gaps}")

    # Experiment C: Evaluate BNB3 +0x0C/+0x0E vs main gx/gy
    gx = [float(r[2]) for r in rows]
    gy = [float(r[3]) for r in rows]
    gz = [float(r[4]) for r in rows]
    gxf = [float(r[5]) for r in rows]
    gyf = [float(r[6]) for r in rows]
    hp = [float(r[7]) for r in rows]
    hy = [float(r[8]) for r in rows]

    # Estimate resting baseline from first 30 samples (or median)
    bx, by = statistics.median(gx[:60]), statistics.median(gy[:60])
    bxf, byf = statistics.median(gxf[:60]), statistics.median(gyf[:60])
    dx = [v - bx for v in gx]
    dy = [v - by for v in gy]
    dxf = [v - bxf for v in gxf]
    dyf = [v - byf for v in gyf]

    # Check clamping of fine channel around +/-2048 or +/-32767
    clamp_2k_x = sum(1 for v in gxf if abs(v) >= 2000) / len(gxf) * 100.0
    clamp_2k_y = sum(1 for v in gyf if abs(v) >= 2000) / len(gyf) * 100.0

    # Full-range and small-motion correlation across lag -3..+3 samples
    print("\n--- Experiment C: BNB3 +0x0C/+0x0E (5.12x Candidate) Correlation ---")
    for label, c_sig, f_sig, cl_pct in (
        ("Pitch (gx vs +0x0C)", dx, dxf, clamp_2k_x),
        ("Yaw   (gy vs +0x0E)", dy, dyf, clamp_2k_y),
    ):
        best = (0.0, 0.0, 0)
        for lag in range(-3, 4):
            a_s = c_sig[max(0, lag) : len(c_sig) + min(0, lag)]
            b_s = f_sig[max(0, -lag) : len(f_sig) + min(0, -lag)]
            r, slope = pearson_r(a_s, b_s)
            if abs(r) > abs(best[0]):
                best = (r, slope, lag)
        # Small-motion subset: 5 < |coarse| < 400 (~0.02..1.6 deg/s)
        sm_c, sm_f = zip(*[(a, b) for a, b in zip(c_sig, f_sig) if 5.0 < abs(a) < 400.0]) if any(5.0 < abs(a) < 400.0 for a in c_sig) else ([], [])
        r_sm, sl_sm = pearson_r(list(sm_c), list(sm_f))
        verdict = "GO (linear fine gyro)" if (abs(best[0]) > 0.98 and abs(r_sm) > 0.95 and best[2] == 0) else "NO-GO (keep raw only, do NOT fuse)"
        print(f"  {label}: best_r={best[0]:+.4f} slope={best[1]:+.3f} lag={best[2]:+d}smp | small_r={r_sm:+.4f} (n={len(sm_c)}) | |v|>=2000: {cl_pct:.1f}% -> {verdict}")

    # Bonus: Check Roll Hall candidates (+0x14, +0x16, +0x1C, +0x1E) vs gz
    print("\n--- Bonus: Roll Hall Candidate Scan vs gz ---")
    for idx, name in ((16, "BNB3+0x14"), (17, "BNB3+0x16"), (18, "BNB3+0x1C"), (19, "BNB3+0x1E")):
        col = [float(r[idx]) for r in rows]
        r_gz, _ = pearson_r(gz, col)
        print(f"  {name}: min={int(min(col)):7d} max={int(max(col)):7d} span={int(max(col)-min(col)):6d} r_vs_gz={r_gz:+.3f}")
    print(f"  Hall_P (+0x18): min={int(min(hp)):7d} max={int(max(hp)):7d} span={int(max(hp)-min(hp)):6d}")
    print(f"  Hall_Y (+0x1A): min={int(min(hy)):7d} max={int(max(hy)):7d} span={int(max(hy)-min(hy)):6d}")


def _load_deploy_ram():
    ext_tools = ROOT / "repos" / "a7r3-ram-extension-menu" / "tools"
    sys.path.insert(0, str(ext_tools))
    import deploy_ram as dr  # type: ignore
    return dr


def run_exp_b() -> int:
    if not OUT_ELF.is_file():
        print("[!] Build first: python tools/run_phase0_cal.py build", file=sys.stderr)
        return 1
    dr = _load_deploy_ram()
    dr.require_usb_runtime()
    data = OUT_ELF.read_bytes()
    with dr.open_usb_drivers() as driver:
        dev = dr.ensure_service_terminal(driver, force=False)
        backend = dr.SenserPlatformBackend(dr.SonySenserCamera(dev))
        sh = lambda cmd, timeout=20: dr.shell_command(dev, cmd, timeout=timeout)
        dr.check_tmpbt_space(sh, len(data) + 65536)
        dr.upload_tmpbt(backend, sh, REMOTE_ELF, data, executable=True)
        out = sh(f"{REMOTE_ELF} rate; /bin/busybox rm -f {REMOTE_ELF}", timeout=20.0)
    out_file = ROOT / "build" / "phase0_exp_b_rate.txt"
    out_file.write_text(out, encoding="utf-8")
    print(f"[+] Saved Experiment B output: {out_file}")
    analyze_capture(out)
    return 0


def arm_capture(tag: str, seconds: int, mode: str = "capture_wait") -> int:
    if not OUT_ELF.is_file():
        print("[!] Build first: python tools/run_phase0_cal.py build", file=sys.stderr)
        return 1
    dr = _load_deploy_ram()
    dr.require_usb_runtime()
    data = OUT_ELF.read_bytes()
    with dr.open_usb_drivers() as driver:
        dev = dr.ensure_service_terminal(driver, force=False)
        backend = dr.SenserPlatformBackend(dr.SonySenserCamera(dev))
        sh = lambda cmd, timeout=15: dr.shell_command(dev, cmd, timeout=timeout)
        dr.check_tmpbt_space(sh, len(data) + 196608)
        dr.upload_tmpbt(backend, sh, REMOTE_ELF, data, executable=True)
        sh("echo -n 'keepalive' > /sys/power/wake_lock 2>/dev/null || true")
        out = sh(
            f"/bin/busybox rm -f {REMOTE_OUT}; "
            f"({REMOTE_ELF} {mode} {seconds} > {REMOTE_OUT} 2>&1; /bin/busybox rm -f {REMOTE_ELF}) </dev/null >/dev/null 2>&1 & "
            f"/bin/busybox sleep 1; /bin/busybox cat {REMOTE_OUT} 2>/dev/null || true",
            timeout=15.0,
        )
        print(f"[+] Armed capture ({tag}, mode={mode}, {seconds}s):\n{out.strip()}")
    return 0


def fetch_capture(tag: str) -> int:
    dr = _load_deploy_ram()
    dr.require_usb_runtime()
    with dr.open_usb_drivers() as driver:
        dev = dr.ensure_service_terminal(driver, force=False)
        sh = lambda cmd, timeout=30: dr.shell_command(dev, cmd, timeout=timeout)
        out = sh(f"/bin/busybox cat {REMOTE_OUT} 2>/dev/null || true", timeout=30.0)
        sh(f"/bin/busybox rm -f {REMOTE_OUT} {REMOTE_ELF}", timeout=10.0)
    out_file = ROOT / "build" / f"phase0_{tag}.txt"
    out_file.write_text(out, encoding="utf-8")
    print(f"[+] Fetched {len(out)} bytes -> {out_file}")
    analyze_capture(out)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="A7R3 Gyroflow v2.0 Phase 0 Calibration Suite")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("build")
    sub.add_parser("exp-b")
    p_arm = sub.add_parser("arm")
    p_arm.add_argument("--tag", default="capture")
    p_arm.add_argument("--seconds", type=int, default=20)
    p_arm.add_argument("--mode", default="capture_wait", choices=["capture_wait", "capture_zoom", "capture"])
    p_fetch = sub.add_parser("fetch")
    p_fetch.add_argument("--tag", default="capture")
    p_an = sub.add_parser("analyze")
    p_an.add_argument("file", type=Path)

    args = ap.parse_args()
    if args.cmd == "build":
        return build_probe()
    if args.cmd == "exp-b":
        return run_exp_b()
    if args.cmd == "arm":
        return arm_capture(args.tag, args.seconds, args.mode)
    if args.cmd == "fetch":
        return fetch_capture(args.tag)
    if args.cmd == "analyze":
        analyze_capture(args.file.read_text(encoding="utf-8", errors="replace"))
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
