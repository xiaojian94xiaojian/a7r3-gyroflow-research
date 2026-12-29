#!/usr/bin/env python3
"""Calibrate Gyroflow v2.0 dynamic zoom lag (C0015) and IBIS Hall gains (C0016) via ffmpeg + numpy.

Extends 4-DOF patch FFT optical flow:
    dx = tx - dtheta * ry + zoom_rate * rx
    dy = ty + dtheta * rx + zoom_rate * ry
to measure:
  1) Exact focal-length encoder latency (ms) by cross-correlating optical-flow zoom_rate
     with d(log(flen_01mm))/dt from .AGYR.
  2) Exact IBIS Hall displacement gains (kx, ky, dt_ibis) by regressing the residual
     optical flow (video_flow - gyro_predicted_flow) against d(hall_y)/dt and d(hall_p)/dt.
"""
from __future__ import annotations

import argparse
import math
import subprocess
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import agyr_parser as ap_mod  # noqa: E402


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
    dy = (py if py <= h // 2 else py - h) + float(np.clip(dy_sub, -0.5, 0.5))
    dx = (px if px <= w // 2 else px - w) + float(np.clip(dx_sub, -0.5, 0.5))
    return dx, dy, peak


def extract_4dof_flow(mp4_path: Path, ffmpeg_exe: str = r"G:\Program Files\FFmpeg\ffmpeg.exe") -> tuple[np.ndarray, float, int, int]:
    w, h = 384, 216
    fps = 30000.0 / 1001.0
    cmd = [
        ffmpeg_exe, "-v", "error", "-i", str(mp4_path),
        "-vf", f"scale={w}:{h}", "-f", "rawvideo", "-pix_fmt", "gray", "-",
    ]
    proc = subprocess.run(cmd, capture_output=True, check=True)
    raw = np.frombuffer(proc.stdout, dtype=np.uint8)
    nframes = len(raw) // (w * h)
    frames = raw[: nframes * w * h].reshape(nframes, h, w).astype(np.float32)

    ps = 96
    win = np.outer(np.hanning(ps), np.hanning(ps)).astype(np.float32)
    xs = [16, 144, 272]
    ys = [12, 108]
    cx, cy = w * 0.5, h * 0.5
    patches = [(x, y, (x + ps * 0.5) - cx, (y + ps * 0.5) - cy) for y in ys for x in xs]

    out = np.zeros((nframes - 1, 4), dtype=np.float64)  # tx, ty, dtheta, zoom_rate
    for i in range(nframes - 1):
        f0, f1 = frames[i], frames[i + 1]
        A_rows, b_rows, w_rows = [], [], []
        for x, y, rx, ry in patches:
            p0 = (f0[y : y + ps, x : x + ps] - f0[y : y + ps, x : x + ps].mean()) * win
            p1 = (f1[y : y + ps, x : x + ps] - f1[y : y + ps, x : x + ps].mean()) * win
            dx, dy, pk = phase_corr_shift(p0, p1)
            if pk > 0.06:
                A_rows.append([1.0, 0.0, -ry, rx])
                b_rows.append(dx)
                w_rows.append(pk)
                A_rows.append([0.0, 1.0, rx, ry])
                b_rows.append(dy)
                w_rows.append(pk)
        if len(A_rows) >= 6:
            A = np.asarray(A_rows, dtype=np.float64)
            b = np.asarray(b_rows, dtype=np.float64)
            wt = np.sqrt(np.asarray(w_rows, dtype=np.float64))[:, None]
            sol, *_ = np.linalg.lstsq(A * wt, b * wt[:, 0], rcond=None)
            out[i] = sol
    return out, fps, w, h


def xcorr_best(a: np.ndarray, b: np.ndarray, max_lag: int) -> tuple[float, int, float]:
    """Return (best_r, best_lag_samples, slope) where b[t + lag] ~ slope * a[t]."""
    best = (0.0, 0, 0.0)
    for lag in range(-max_lag, max_lag + 1):
        if lag >= 0:
            x, y = a[: len(a) - lag], b[lag:]
        else:
            x, y = a[-lag:], b[: len(b) + lag]
        if len(x) < 30:
            continue
        xm, ym = x - x.mean(), y - y.mean()
        denom = math.sqrt(float(np.dot(xm, xm) * np.dot(ym, ym)))
        if denom < 1e-12:
            continue
        r = float(np.dot(xm, ym)) / denom
        if abs(r) > abs(best[0]):
            slope = float(np.dot(xm, ym)) / max(float(np.dot(xm, xm)), 1e-12)
            best = (r, lag, slope)
    return best


def main() -> int:
    ap = argparse.ArgumentParser(description="Calibrate dynamic zoom lag and IBIS Hall gains.")
    ap.add_argument("mp4", type=Path)
    ap.add_argument("agyr", type=Path)
    ap.add_argument("--mode", choices=["zoom", "ibis"], required=True)
    args = ap.parse_args()

    res = ap_mod.parse_agyr(args.agyr)
    flow, fps, w, _h = extract_4dof_flow(args.mp4)
    t_vid = (np.arange(len(flow)) + 0.5) / fps

    t0 = res.samples[0].monotonic_us
    t_agyr = np.array([(s.monotonic_us - t0) / 1e6 for s in res.samples], dtype=np.float64)
    bx, by, bz = ap_mod.estimate_zero_bias(res.samples)
    gx_rad = np.array([(s.gx_c - bx) * ap_mod.GYRO_RAD_PER_LSB_XY for s in res.samples])
    gy_rad = np.array([(s.gy_c - by) * ap_mod.GYRO_RAD_PER_LSB_XY for s in res.samples])
    gz_rad = np.array([(s.gz - bz) * ap_mod.GYRO_RAD_PER_LSB_Z for s in res.samples])
    flen = np.array([s.flen_01mm / 10.0 for s in res.samples], dtype=np.float64)
    hp = np.array([s.hall_p for s in res.samples], dtype=np.float64)
    hy = np.array([s.hall_y for s in res.samples], dtype=np.float64)

    # First lock video-to-agyr sync offset using focal-length-independent Roll rate (dtheta vs gz)!
    # Sample both onto a common 60 Hz grid for +/- 2.0 s search
    t_grid = np.arange(0.0, min(t_vid[-1], t_agyr[-1]), 1.0 / 60.0)
    vid_roll = np.interp(t_grid, t_vid, flow[:, 2] * fps)
    agyr_roll = np.interp(t_grid, t_agyr, gz_rad)
    r_roll, lag_roll, sl_roll = xcorr_best(vid_roll, agyr_roll, max_lag=90)
    # Also check Yaw (tx vs gy)
    vid_tx = np.interp(t_grid, t_vid, flow[:, 0] * fps)
    agyr_yaw = np.interp(t_grid, t_agyr, gy_rad)
    r_yaw, lag_yaw, _ = xcorr_best(vid_tx, agyr_yaw, max_lag=90)
    sync_lag = lag_roll if abs(r_roll) >= abs(r_yaw) else lag_yaw
    sync_ms = sync_lag * (1000.0 / 60.0)
    print(f"[+] Video<->AGYR sync: roll_r={r_roll:+.4f} (lag={lag_roll*1000/60:+.1f}ms) | yaw_r={r_yaw:+.4f} (lag={lag_yaw*1000/60:+.1f}ms) -> using {sync_ms:+.1f} ms")

    # Align AGYR signals onto video time axis using sync_ms
    t_sync = t_vid + (sync_ms / 1000.0)

    if args.mode == "zoom":
        # Optical flow zoom rate s(t) = df/f per frame -> per sec: flow[:, 3] * fps
        vid_zoom = flow[:, 3] * fps
        fl_sync = np.interp(t_sync, t_agyr, flen)
        # Smooth fl_sync slightly then take d(log(f))/dt
        dlogf = np.gradient(np.log(np.clip(fl_sync, 10.0, 500.0)), 1.0 / fps)
        r_z, lag_z, sl_z = xcorr_best(vid_zoom, dlogf, max_lag=15)
        lag_z_ms = lag_z * (1000.0 / fps)
        print(f"[+] ZOOM Calibration ({args.mp4.name}):")
        print(f"    Focal range: {flen.min():.1f} .. {flen.max():.1f} mm")
        print(f"    Optical zoom_rate vs d(log flen)/dt: r={r_z:+.4f}, encoder_lag={lag_z_ms:+.1f} ms ({lag_z:+d} vid frames), scale_slope={sl_z:+.3f}")
        # Cumulative optical scale factor from start to peak focal length
        cum_opt_scale = math.exp(float(np.sum(flow[: int(np.argmax(fl_sync)), 3])))
        nom_ratio = float(fl_sync.max() / max(fl_sync[0], 1.0))
        print(f"    Nominal focal ratio: {nom_ratio:.3f}x | Integrated optical zoom ratio: {cum_opt_scale:.3f}x")
    else:
        # IBIS mode: compare video translation (tx, ty) vs gyro angular rate AND Hall velocity
        fl_med = float(np.median(flen))
        fx_small = (fl_med / res.header.sensor_width_mm) * w  # px in 384x216 frame
        gx_s = np.interp(t_sync, t_agyr, gx_rad)
        gy_s = np.interp(t_sync, t_agyr, gy_rad)
        dhp = np.gradient(np.interp(t_sync, t_agyr, hp), 1.0 / fps)
        dhy = np.gradient(np.interp(t_sync, t_agyr, hy), 1.0 / fps)
        tx_rate = flow[:, 0] * fps
        ty_rate = flow[:, 1] * fps

        # Fit 2-regressor linear model: tx_rate ~ c_gyro * gy_s + c_hall * dhy (and ty_rate ~ c_gyro * gx_s + c_hall * dhp)
        for axis, v_rate, g_rate, dh_rate, h_name in (
            ("X / Yaw  ", tx_rate, gy_s, dhy, "dHall_Y/dt"),
            ("Y / Pitch", ty_rate, gx_s, dhp, "dHall_P/dt"),
        ):
            # Baseline: gyro only
            cg_only = float(np.dot(g_rate, v_rate)) / max(float(np.dot(g_rate, g_rate)), 1e-12)
            pred_g = cg_only * g_rate
            rms_g = float(np.sqrt(np.mean((v_rate - pred_g) ** 2)))

            # Joint: gyro + Hall velocity
            X = np.column_stack([g_rate, dh_rate])
            coef, *_ = np.linalg.lstsq(X, v_rate, rcond=None)
            pred_gh = X @ coef
            rms_gh = float(np.sqrt(np.mean((v_rate - pred_gh) ** 2)))
            improv = (1.0 - rms_gh / max(rms_g, 1e-9)) * 100.0
            # Convert pixel/LSB at 384px width -> normalized fraction of frame width per Hall LSB
            k_norm = coef[1] / w
            print(f"[+] IBIS {axis} (fl={fl_med:.1f}mm, fx_384={fx_small:.1f}px):")
            print(f"    Gyro-only RMS={rms_g:.2f} px/s (c_g={cg_only:+.1f}) -> Gyro+{h_name} RMS={rms_gh:.2f} px/s (improvement={improv:+.1f}%)")
            print(f"    Fitted c_gyro={coef[0]:+.1f} px/rad, c_hall={coef[1]:+.5f} px/LSB (norm k={k_norm:+.7f} frame/LSB)")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
