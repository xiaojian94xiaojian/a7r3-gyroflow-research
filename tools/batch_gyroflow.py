#!/usr/bin/env python3
"""Batch-pair and auto-sync Sony A7R3 MP4 clips with v2.0 .AGYR or v1.2 .GCSV + .gyroflow presets.

When a lossless .AGYR file is present alongside a clip, this script runs the v2.0 offline
precision pipeline (agyr_parser.py):
  - Truncation recovery, widx/timestamp gap check, Roll saturation interpolation
  - Dynamic per-frame focal length injection into Gyroflow v4 JSON (file_metadata.lens_params)
  - Optional IBIS Hall sensor displacement export (camera_stab_data)
  - Compatible 60 Hz .GCSV sidecar export (orientation,yxz, 0.000100 rad/s/cnt)
Then invokes Gyroflow CLI for automatic optical-flow sync and/or rendering.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import agyr_parser as ap_mod  # noqa: E402


def find_gyroflow_exe(explicit: str | None) -> str | None:
    if explicit:
        return explicit if Path(explicit).is_file() else None
    env_p = os.environ.get("GYROFLOW_EXE")
    if env_p and Path(env_p).is_file():
        return env_p
    for cand in (
        shutil.which("gyroflow"),
        shutil.which("Gyroflow"),
        r"E:\cs\tools\Gyroflow\Gyroflow.exe",
        r"C:\Program Files\Gyroflow\Gyroflow.exe",
    ):
        if cand and Path(cand).is_file():
            return str(cand)
    return None


def discover_pairs(root: Path) -> list[tuple[Path, Path | None, Path | None, Path | None]]:
    """Find matching (MP4, AGYR, GCSV, preset) tuples under an SD root or flat folder."""
    clip_dirs = [root / "PRIVATE" / "M4ROOT" / "CLIP", root]
    gyro_dirs = [root / "GYRO", root]

    mp4s: dict[str, Path] = {}
    for d in clip_dirs:
        if d.is_dir():
            for p in sorted(d.iterdir()):
                if p.is_file() and p.suffix.lower() == ".mp4":
                    mp4s.setdefault(p.stem.upper(), p)

    agyrs: dict[str, Path] = {}
    gcsvs: dict[str, Path] = {}
    presets: dict[str, Path] = {}
    for d in gyro_dirs:
        if d.is_dir():
            for p in sorted(d.iterdir()):
                if not p.is_file():
                    continue
                suf = p.suffix.lower()
                if suf == ".agyr":
                    agyrs.setdefault(p.stem.upper(), p)
                elif suf == ".gcsv":
                    gcsvs.setdefault(p.stem.upper(), p)
                elif suf == ".gyroflow":
                    presets.setdefault(p.stem.upper(), p)

    pairs: list[tuple[Path, Path | None, Path | None, Path | None]] = []
    for stem in sorted(mp4s):
        if stem in agyrs or stem in gcsvs:
            pairs.append((mp4s[stem], agyrs.get(stem), gcsvs.get(stem), presets.get(stem)))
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
    ap = argparse.ArgumentParser(description="Pair and batch-sync Sony A7R3 MP4 + .AGYR/.GCSV + .gyroflow presets.")
    ap.add_argument("source", type=Path, help="SD card root (e.g. F:\\) or flat folder containing MP4 + AGYR/GCSV")
    ap.add_argument("--out", type=Path, default=None, help="Output folder for v2.0 projects / synced renders")
    ap.add_argument("--gyroflow", default=None, help="Path to Gyroflow executable (or set GYROFLOW_EXE)")
    ap.add_argument("--focal-lag", type=int, default=0, help="Zoom encoder lag shift in 60 Hz samples")
    ap.add_argument("--auto-hall", dest="auto_hall", action="store_true", default=True,
                    help="Automatically apply calibrated IBIS Hall velocity compensation when IBIS is active (default: on)")
    ap.add_argument("--no-auto-hall", dest="auto_hall", action="store_false",
                    help="Disable automatic IBIS Hall velocity compensation")
    ap.add_argument("--ibis-kx", type=float, default=ap_mod.A7R3_IBIS_YAW_MM_PER_LSB,
                    help="Calibrated IBIS Hall Yaw shift (mm/LSB, default A7R3=-2.25e-4)")
    ap.add_argument("--ibis-ky", type=float, default=ap_mod.A7R3_IBIS_PITCH_MM_PER_LSB,
                    help="Calibrated IBIS Hall Pitch shift (mm/LSB, default A7R3=-2.00e-4)")
    ap.add_argument("--export-agyr", action="store_true", help="Convert .AGYR to v4 .gyroflow + .GCSV without running Gyroflow CLI")
    ap.add_argument("--sync", action="store_true", help="Run Gyroflow CLI auto-sync and export .gyroflow project")
    ap.add_argument("--render", action="store_true", help="Run Gyroflow CLI auto-sync and render stabilized MP4")
    ap.add_argument("--overwrite", action="store_true", help="Overwrite existing output files")
    args = ap.parse_args()

    pairs = discover_pairs(args.source.resolve())
    if not pairs:
        print(f"[!] No paired MP4 + AGYR/GCSV files found under: {args.source}")
        return 1

    print(f"[+] Found {len(pairs)} paired clip(s) under {args.source}:")
    for mp4, agyr, gcsv, preset in pairs:
        if agyr:
            res = ap_mod.parse_agyr(agyr)
            fls = [s.flen_01mm / 10.0 for s in res.samples if s.flen_01mm > 0]
            fl_desc = f"{min(fls):.1f}-{max(fls):.1f}mm" if fls else "manual"
            info = (
                f"AGYR v{res.header.version} ({len(res.samples)} smp, {res.header.lens_model}, "
                f"{fl_desc}, drops={res.dropped_slot_events}, roll_sat={res.roll_sat_count})"
            )
        else:
            info = read_gcsv_summary(gcsv) if gcsv else ""
        tags = "+".join(x.name for x in (agyr, gcsv, preset) if x)
        print(f"  - {mp4.name}  +  [{tags}]  {info}")

    if not (args.export_agyr or args.sync or args.render):
        return 0

    out_dir = (args.out or (args.source / "GYRO_V2_OUT")).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    gf_exe = find_gyroflow_exe(args.gyroflow) if (args.sync or args.render) else None
    if (args.sync or args.render) and not gf_exe:
        print("[!] Gyroflow executable not found. Pass --gyroflow /path/to/Gyroflow or set GYROFLOW_EXE.", file=sys.stderr)
        return 2

    for mp4, agyr, gcsv, preset in pairs:
        eff_gcsv = gcsv
        eff_preset = preset
        if agyr is not None:
            res = ap_mod.parse_agyr(agyr)
            use_hall = bool(args.auto_hall and res.header.ibis_movie)
            eff_gcsv = ap_mod.export_compat_gcsv(
                res,
                out_dir / f"{mp4.stem}.GCSV",
                enable_ibis_hall_comp=use_hall,
                ibis_pitch_mm_per_lsb=args.ibis_ky,
                ibis_yaw_mm_per_lsb=args.ibis_kx,
            )
            proj = ap_mod.build_gyroflow_v4_project(
                res,
                video_path=str(mp4),
                gcsv_path=str(eff_gcsv),
                focal_lag_samples=args.focal_lag,
                ibis_kx=args.ibis_kx if use_hall else 0.0,
                ibis_ky=args.ibis_ky if use_hall else 0.0,
            )
            eff_preset = out_dir / f"{mp4.stem}_v2_preset.gyroflow"
            eff_preset.write_text(json.dumps(proj, indent=2), encoding="utf-8")
            knots = len(proj["gyro_source"]["file_metadata"]["lens_params"])
            hall_tag = " + IBIS Hall comp" if use_hall else ""
            print(f"[+] Built v2.0 project for {mp4.name}: {eff_preset.name} ({knots} dynamic zoom knots{hall_tag})")

        if not (args.sync or args.render):
            continue

        assert gf_exe is not None and eff_gcsv is not None
        cmd = [gf_exe, str(mp4), "-g", str(eff_gcsv)]
        if eff_preset:
            cmd += ["--preset", str(eff_preset)]
        if args.overwrite:
            cmd.append("-f")
        if args.sync and not args.render:
            cmd += ["--export-project", "1"]
        else:
            out_mp4 = (out_dir / f"{mp4.stem}_stabilized.mp4").as_posix()
            cmd += ["-p", f"{{'output_path':'{out_mp4}'}}"]

        print(f"\n[*] Running Gyroflow for {mp4.name} ...")
        res_run = subprocess.run(cmd)
        if res_run.returncode != 0:
            print(f"[!] Gyroflow exited with {res_run.returncode} for {mp4.name}", file=sys.stderr)
            return res_run.returncode

        if args.sync and not args.render:
            exported = mp4.with_suffix(".gyroflow")
            if exported.is_file():
                final_path = out_dir / exported.name
                if exported.parent.resolve() != out_dir:
                    shutil.move(str(exported), str(final_path))
                if agyr is not None:
                    synced_doc = json.loads(final_path.read_text(encoding="utf-8"))
                    ap_mod.inject_v2_metadata_into_synced_project(
                        synced_doc, res, focal_lag_samples=args.focal_lag
                    )
                    final_path.write_text(json.dumps(synced_doc, indent=2), encoding="utf-8")
                    lp_n = len(synced_doc["gyro_source"]["file_metadata"]["lens_params"])
                    print(f"[+] Saved synced v2.0 project: {final_path} (injected {lp_n} dynamic LensParams knots + readout)")
                else:
                    print(f"[+] Saved synced project: {final_path}")

    print("\n[+] Batch complete.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
