#!/usr/bin/env python3
"""Verify Sony A7R3 60 Hz Bonobo gyro capture against recorded MP4 via pure ffmpeg + numpy optical flow."""
from __future__ import annotations

import argparse
import shutil
import subprocess
from pathlib import Path

import numpy as np


def phase_corr_shift(a: np.ndarray, b: np.ndarray) -> tuple[float, float, float]:
    fa = np.fft.rfft2(a)
    fb = np.fft.rfft2(b)
    cross = fb * np.conj(fa)
    corr = np.fft.irfft2(cross / (np.abs(cross) + 1e-8), s=a.shape)
    h, w = corr.shape
    py, px = divmod(int(np.argmax(corr)), w)
    peak = float(corr[py, px])
    ym, yp = (py - 1) % h, (py + 1) % h
    xm, xp = (px - 1) % w, (px + 1) % w
    dy_sub = 0.5 * (corr[ym, px] - corr[yp, px]) / (corr[ym, px] - 2.0 * corr[py, px] + corr[yp, px] + 1e-9)
    dx_sub = 0.5 * (corr[py, xm] - corr[py, xp]) / (corr[py, xm] - 2.0 * corr[py, px] + corr[py, xp] + 1e-9)
    dy = (py if py <= h // 2 else py - h) + np.clip(dy_sub, -0.5, 0.5)
    dx = (px if px <= w // 2 else px - w) + np.clip(dx_sub, -0.5, 0.5)
    return float(dx), float(dy), peak


def extract_video_motion(mp4_path: Path, ffmpeg_exe: str, fps: float = 30000.0 / 1001.0) -> tuple[np.ndarray, int, int]:
    w, h = 384, 216
    cmd = [ffmpeg_exe, "-v", "error", "-i", str(mp4_path), "-vf", f"scale={w}:{h}", "-f", "rawvideo", "-pix_fmt", "gray", "-"]
    proc = subprocess.run(cmd, capture_output=True, check=True)
    raw = np.frombuffer(proc.stdout, dtype=np.uint8)
    nframes = len(raw) // (w * h)
    frames = raw[: nframes * w * h].reshape(nframes, h, w).astype(np.float32)

    ps = 96
    win = np.outer(np.hanning(ps), np.hanning(ps)).astype(np.float32)
    cx, cy = w * 0.5, h * 0.5
    patch_coords = [(x, y, (x + ps * 0.5) - cx, (y + ps * 0.5) - cy) for y in (12, 108) for x in (32, 144, 256)]

    motions = []
    for i in range(nframes - 1):
        f0, f1 = frames[i], frames[i + 1]
        A_rows, b_rows, w_rows = [], [], []
        for x, y, rx, ry in patch_coords:
            p0 = f0[y : y + ps, x : x + ps]
            p1 = f1[y : y + ps, x : x + ps]
            dx, dy, pk = phase_corr_shift((p0 - p0.mean()) * win, (p1 - p1.mean()) * win)
            if pk > 0.08:
                A_rows.extend(([1.0, 0.0, -ry], [0.0, 1.0, rx]))
                b_rows.extend((dx, dy))
                w_rows.extend((pk, pk))
        if len(w_rows) >= 6:
            A = np.array(A_rows, dtype=np.float64)
            b = np.array(b_rows, dtype=np.float64)
            wt = np.sqrt(np.array(w_rows, dtype=np.float64))[:, None]
            sol, _, _, _ = np.linalg.lstsq(A * wt, b * wt[:, 0], rcond=None)
            tx, ty, dth, conf = float(sol[0]), float(sol[1]), float(sol[2]), float(np.mean(w_rows))
        else:
            tx = ty = dth = conf = 0.0
        motions.append(((i + 0.5) / fps, tx * fps, ty * fps, dth * fps, conf))
    return np.array(motions, dtype=np.float64), w, h


def find_best_offset(t_v: np.ndarray, v_sig: np.ndarray, t_g: np.ndarray, g_sig: np.ndarray) -> tuple[float, float]:
    best_off, best_r = 0.0, 0.0
    for off in np.linspace(-8.0, 8.0, 1601):
        g_i = np.interp(t_v + off, t_g, g_sig, left=0.0, right=0.0)
        valid = (t_v + off >= t_g[0]) & (t_v + off <= t_g[-1])
        if valid.sum() < 150:
            continue
        r = float(np.corrcoef(v_sig[valid], g_i[valid])[0, 1])
        if abs(r) > abs(best_r):
            best_r, best_off = r, float(off)
    return best_off, best_r


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--mp4", type=Path, required=True, help="Recorded MP4 video file")
    ap.add_argument("--cap", type=Path, required=True, help="Raw gyro_live_capture.txt from gyro_mem_probe")
    ap.add_argument("--out-gcsv", type=Path, default=None, help="Optional calibrated .gcsv output path")
    ap.add_argument("--ffmpeg", default=None, help="Path to ffmpeg executable (defaults to PATH)")
    args = ap.parse_args()

    ffmpeg_exe = args.ffmpeg or shutil.which("ffmpeg")
    if not ffmpeg_exe:
        raise RuntimeError("ffmpeg not found in PATH; pass --ffmpeg")

    motions, w, _ = extract_video_motion(args.mp4, ffmpeg_exe)
    t_v, vx, vy, vroll, conf = motions[:, 0], motions[:, 1], motions[:, 2], motions[:, 3], motions[:, 4]

    lines = args.cap.read_text(encoding="utf-8").splitlines()
    rows = np.array([[int(x) for x in l.split(",")[1:]] for l in lines if l.startswith("R,")], dtype=np.float64)
    t_g = np.arange(len(rows)) / 60.0
    g = np.column_stack([rows[:, 2] - (-25.98), rows[:, 3] - 29.09, rows[:, 4] - 1906.92])
    acc = rows[:, 15:18]

    off_p, r_p = find_best_offset(t_v, vy, t_g, g[:, 0])
    off_y, r_y = find_best_offset(t_v, vx, t_g, g[:, 1])
    off_r, r_r = find_best_offset(t_v, vroll, t_g, g[:, 2])
    off = float(np.median([off_p, off_y, off_r]))
    print(f"Sync: Pitch={off_p:+.4f}s (R={r_p:+.4f}), Yaw={off_y:+.4f}s (R={r_y:+.4f}), Roll={off_r:+.4f}s (R={r_r:+.4f}) -> {off:+.4f}s")

    valid = (t_v + off >= t_g[0]) & (t_v + off <= t_g[-1]) & (conf > 0.12)
    gz_v = np.interp(t_v + off, t_g, g[:, 2])
    mr = valid & (np.abs(gz_v) > 100) & (np.abs(gz_v) < 1650)
    k_roll = float(np.dot(gz_v[mr], vroll[mr]) / np.dot(gz_v[mr], gz_v[mr]))
    print(f"Focal-length-independent Roll gscale_z = {abs(k_roll):.6f} rad/s/cnt ({abs(k_roll)*180/np.pi:.5f} deg/s/cnt)")

    if args.out_gcsv:
        gscale, ascale, gxy, gz_s = 0.0001, 1.0 / 16384.0, 0.001200, 0.000394
        out = [
            "GYROFLOW IMU LOG", "version,1.3", "id,sony_ilce_7rm3_fw310_bonobo60",
            "orientation,yxz", "tscale,0.000001", f"gscale,{gscale:.6f}", f"ascale,{ascale:.8f}",
            "t,gx,gy,gz,ax,ay,az",
        ]
        for i in range(len(t_g)):
            tu = int(round(t_g[i] * 1e6))
            out.append(
                f"{tu},{int(round(g[i,0]*gxy/gscale))},{int(round(g[i,1]*gxy/gscale))},"
                f"{int(round(g[i,2]*gz_s/gscale))},{int(acc[i,0])},{int(acc[i,1])},{int(acc[i,2])}"
            )
        args.out_gcsv.write_text("\n".join(out) + "\n", encoding="utf-8")
        print(f"[+] Wrote {args.out_gcsv} ({len(t_g)} samples)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
