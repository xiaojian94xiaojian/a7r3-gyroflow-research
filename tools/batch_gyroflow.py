#!/usr/bin/env python3
"""Batch-pair and auto-sync Sony A7R3 MP4 clips with pure-RAM /GYRO/Cxxxx.GCSV + .gyroflow presets.

Usage:
  # List all paired clips on an SD card (or copied project folder)
  python tools/batch_gyroflow.py F:\\

  # Auto-sync every paired clip and export ready-to-open .gyroflow projects
  python tools/batch_gyroflow.py F:\\ --sync --out D:\\a7r3_work --gyroflow /path/to/Gyroflow

  # Batch auto-sync AND render stabilized MP4s
  python tools/batch_gyroflow.py F:\\ --render --out D:\\a7r3_work --gyroflow /path/to/Gyroflow
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path


def find_gyroflow_exe(explicit: str | None) -> str | None:
    if explicit:
        return explicit if Path(explicit).is_file() else None
    env_p = os.environ.get("GYROFLOW_EXE")
    if env_p and Path(env_p).is_file():
        return env_p
    found = shutil.which("gyroflow") or shutil.which("Gyroflow")
    return found


def discover_pairs(root: Path) -> list[tuple[Path, Path, Path | None]]:
    """Find matching (MP4, GCSV, optional .gyroflow preset) triples under an SD root or flat folder."""
    clip_dirs = [root / "PRIVATE" / "M4ROOT" / "CLIP", root]
    gyro_dirs = [root / "GYRO", root]

    mp4s: dict[str, Path] = {}
    for d in clip_dirs:
        if d.is_dir():
            for p in sorted(d.iterdir()):
                if p.is_file() and p.suffix.lower() == ".mp4":
                    mp4s.setdefault(p.stem.upper(), p)

    gcsvs: dict[str, Path] = {}
    presets: dict[str, Path] = {}
    for d in gyro_dirs:
        if d.is_dir():
            for p in sorted(d.iterdir()):
                if not p.is_file():
                    continue
                suf = p.suffix.lower()
                if suf == ".gcsv":
                    gcsvs.setdefault(p.stem.upper(), p)
                elif suf == ".gyroflow":
                    presets.setdefault(p.stem.upper(), p)

    pairs: list[tuple[Path, Path, Path | None]] = []
    for stem in sorted(mp4s):
        if stem in gcsvs:
            pairs.append((mp4s[stem], gcsvs[stem], presets.get(stem)))
    return pairs


def read_gcsv_summary(gcsv: Path) -> str:
    meta: dict[str, str] = {}
    try:
        with gcsv.open("r", encoding="utf-8", errors="replace") as f:
            for _ in range(20):
                line = f.readline()
                if not line or line.startswith("t,"):
                    break
                if "," in line:
                    k, v = line.strip().split(",", 1)
                    meta[k] = v
    except OSError:
        return ""
    parts = []
    if "lens_model" in meta:
        parts.append(meta["lens_model"])
    if "focal_length" in meta:
        parts.append(f"{meta['focal_length']}mm")
    if "frame_readout_time" in meta:
        parts.append(f"RS={meta['frame_readout_time']}ms")
    if "note" in meta:
        parts.append(meta["note"])
    return " | ".join(parts)


def main() -> int:
    ap = argparse.ArgumentParser(description="Pair and batch-sync Sony A7R3 MP4 + GCSV + .gyroflow presets.")
    ap.add_argument("source", type=Path, help="SD card root (e.g. F:\\) or flat folder containing MP4 + GCSV")
    ap.add_argument("--out", type=Path, default=None, help="Output folder for copied/synced projects or renders")
    ap.add_argument("--gyroflow", default=None, help="Path to Gyroflow executable (or set GYROFLOW_EXE)")
    ap.add_argument("--sync", action="store_true", help="Run Gyroflow CLI auto-sync and export .gyroflow project")
    ap.add_argument("--render", action="store_true", help="Run Gyroflow CLI auto-sync and render stabilized MP4")
    ap.add_argument("--overwrite", action="store_true", help="Overwrite existing output files")
    args = ap.parse_args()

    pairs = discover_pairs(args.source.resolve())
    if not pairs:
        print(f"[!] No paired MP4 + GCSV files found under: {args.source}")
        return 1

    print(f"[+] Found {len(pairs)} paired clip(s) under {args.source}:")
    for mp4, gcsv, preset in pairs:
        info = read_gcsv_summary(gcsv)
        p_tag = preset.name if preset else "no-preset"
        print(f"  - {mp4.name}  +  {gcsv.name}  ({p_tag})  {info}")

    if not args.sync and not args.render:
        return 0

    gf_exe = find_gyroflow_exe(args.gyroflow)
    if not gf_exe:
        print("[!] Gyroflow executable not found. Pass --gyroflow /path/to/Gyroflow or set GYROFLOW_EXE.", file=sys.stderr)
        return 2

    out_dir = (args.out or (args.source / "GYRO_SYNCED")).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    for mp4, gcsv, preset in pairs:
        cmd = [gf_exe, str(mp4), "-g", str(gcsv)]
        if preset:
            cmd += ["--preset", str(preset)]
        if args.overwrite:
            cmd.append("-f")
        if args.sync and not args.render:
            cmd += ["--export-project", "1"]
        else:
            out_mp4 = (out_dir / f"{mp4.stem}_stabilized.mp4").as_posix()
            cmd += ["-p", f"{{'output_path':'{out_mp4}'}}"]

        print(f"\n[*] Running Gyroflow for {mp4.name} ...")
        res = subprocess.run(cmd)
        if res.returncode != 0:
            print(f"[!] Gyroflow exited with {res.returncode} for {mp4.name}", file=sys.stderr)
            return res.returncode

        if args.sync and not args.render:
            exported = mp4.with_suffix(".gyroflow")
            if exported.is_file() and exported.parent.resolve() != out_dir:
                shutil.move(str(exported), str(out_dir / exported.name))
                print(f"[+] Saved synced project: {out_dir / exported.name}")

    print("\n[+] Batch complete.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
