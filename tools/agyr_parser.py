#!/usr/bin/env python3
"""Sony A7R3 (FW 3.10) Gyroflow v2.0 .agyr binary parser and offline precision pipeline.

Reads 128-byte header + 32-byte little-endian records (matching src/gyro_rec/a7r3_agyr_fmt.h):
  - Truncation-safe recovery: valid_count = (file_size - header_size) // record_size
  - Gap / overrun detection via monotonic_us and 16-slot widx
  - Roll saturation detection & linear interpolation protection
  - Optional Phase-0-gated 5.12x fine channel soft hysteresis fusion
  - Dynamic focal length zero-phase smoothing + lag shift
  - Exports Gyroflow v1.7.1-compatible .gyroflow v4 JSON (with file_metadata.lens_params
    and camera_stab_data) plus backwards-compatible 60 Hz .GCSV sidecar.
"""
from __future__ import annotations

import dataclasses
import json
import math
import struct
from pathlib import Path
from typing import Iterable, Sequence

AGYR_MAGIC = b"AGYR0002"
AGYR_VERSION = 2
AGYR_HEADER_SIZE = 128
AGYR_RECORD_SIZE = 40

HDR_FLAG_HALL_LE = 1 << 0
HDR_FLAG_PREROLL = 1 << 1
HDR_FLAG_PREAD64 = 1 << 2

SMP_FLAG_IBIS_ON = 1 << 0
SMP_FLAG_DROPPED = 1 << 1
SMP_FLAG_EVENT = 1 << 2
SMP_FLAG_ROLL_SAT = 1 << 3

# Little-endian structs matching src/gyro_rec/a7r3_agyr_fmt.h
_HDR_STRUCT = struct.Struct("<8sHHHHQ48sHHHHHH44s")
_SMP_STRUCT = struct.Struct("<QHHhhhhhhhhhhHHHH")

assert _HDR_STRUCT.size == AGYR_HEADER_SIZE
assert _SMP_STRUCT.size == AGYR_RECORD_SIZE

# Hardware-verified A7R3 FW 3.10 calibration constants (exact match with a7r3_gyro_rec.c)
#   Pitch/Yaw: 0.001200 rad/s/LSB  (= 0.0687549 deg/s/LSB)
#   Roll     : 0.000394 rad/s/LSB  (= 0.0225745 deg/s/LSB, 3.046x higher sensitivity)
#   BNB3 +0x0C/+0x0E: Phase-0 verified 5.47x / 5.39x gain, 12-bit +/-2048 rail (+/-1.5 deg/s), No-Go default
GYRO_RAD_PER_LSB_XY = 0.001200
GYRO_RAD_PER_LSB_Z = 0.000394
GYRO_FINE_GAIN_X = 5.4712
GYRO_FINE_GAIN_Y = 5.3900
# Calibrated A7R3 IBIS physical Hall shift (mm per Hall LSB; negative because IBIS opposes body rotation)
A7R3_IBIS_PITCH_MM_PER_LSB = -2.00e-4
A7R3_IBIS_YAW_MM_PER_LSB = -2.25e-4
ACCEL_G_PER_LSB = 0.00006104
DEFAULT_BIAS_X = -25.98
DEFAULT_BIAS_Y = 29.09
DEFAULT_BIAS_Z = 1906.92
ROLL_SAT_THRESHOLD = 32000


@dataclasses.dataclass
class AgyrHeader:
    magic: bytes
    version: int
    header_size: int
    record_size: int
    sample_rate_x100: int
    start_mono_us: int
    lens_model: str
    mov_size_req: int
    frate_req: int
    eff_apsc: int
    ibis_movie: int
    manual_flen_mm: int
    flags: int
    reserved: bytes = b"\x00" * 44

    @property
    def sample_rate_hz(self) -> float:
        return self.sample_rate_x100 / 100.0

    @property
    def is_4k(self) -> bool:
        return self.mov_size_req == 4

    @property
    def is_apsc(self) -> bool:
        return self.eff_apsc != 0

    @property
    def readout_ms(self) -> float:
        if self.is_4k:
            return 16.0 if self.is_apsc else 24.5
        return 6.1 if self.is_apsc else 13.6

    @property
    def frame_dims(self) -> tuple[int, int]:
        return (3840, 2160) if self.is_4k else (1920, 1080)

    @property
    def sensor_width_mm(self) -> float:
        return 23.5 if self.is_apsc else 35.9

    def pack(self) -> bytes:
        lens_raw = self.lens_model.encode("ascii", errors="replace")[:47]
        lens_padded = lens_raw + b"\x00" * (48 - len(lens_raw))
        res_padded = (self.reserved + b"\x00" * 44)[:44]
        return _HDR_STRUCT.pack(
            self.magic,
            self.version,
            self.header_size,
            self.record_size,
            self.sample_rate_x100,
            self.start_mono_us,
            lens_padded,
            self.mov_size_req,
            self.frate_req,
            self.eff_apsc,
            self.ibis_movie,
            self.manual_flen_mm,
            self.flags,
            res_padded,
        )


@dataclasses.dataclass
class AgyrSample:
    monotonic_us: int
    widx: int
    flags: int
    gx_c: int
    gy_c: int
    gz: int
    gx_f: int
    gy_f: int
    ax: int
    ay: int
    az: int
    hall_p: int
    hall_y: int
    flen_01mm: int
    hall_r: int = 0
    temp_raw: int = 0
    reserved: int = 0

    def pack(self) -> bytes:
        return _SMP_STRUCT.pack(
            self.monotonic_us,
            self.widx,
            self.flags,
            self.gx_c,
            self.gy_c,
            self.gz,
            self.gx_f,
            self.gy_f,
            self.ax,
            self.ay,
            self.az,
            self.hall_p,
            self.hall_y,
            self.flen_01mm,
            self.hall_r,
            self.temp_raw,
            self.reserved,
        )


@dataclasses.dataclass
class AgyrParseResult:
    header: AgyrHeader
    samples: list[AgyrSample]
    truncated_tail_bytes: int
    dropped_slot_events: int
    roll_sat_count: int
    event_indices: list[int]


def write_agyr(path: Path, header: AgyrHeader, samples: Sequence[AgyrSample]) -> int:
    """Serialize header + samples to a binary .agyr file."""
    with path.open("wb") as f:
        f.write(header.pack())
        for s in samples:
            f.write(s.pack())
    return AGYR_HEADER_SIZE + len(samples) * AGYR_RECORD_SIZE


def parse_agyr_bytes(data: bytes) -> AgyrParseResult:
    """Parse raw .agyr bytes with graceful tail truncation recovery."""
    if len(data) < AGYR_HEADER_SIZE:
        raise ValueError(f"Truncated .agyr header: {len(data)} < {AGYR_HEADER_SIZE} bytes")

    fields = _HDR_STRUCT.unpack_from(data, 0)
    magic = fields[0]
    if magic != AGYR_MAGIC:
        raise ValueError(f"Invalid .agyr magic: {magic!r} (expected {AGYR_MAGIC!r})")

    version, hdr_size, rec_size = fields[1], fields[2], fields[3]
    if version != AGYR_VERSION:
        raise ValueError(f"Unsupported .agyr version: {version}")
    if hdr_size < AGYR_HEADER_SIZE or rec_size != AGYR_RECORD_SIZE:
        raise ValueError(f"Unexpected layout: header_size={hdr_size}, record_size={rec_size}")

    lens_str = fields[6].split(b"\x00", 1)[0].decode("ascii", errors="replace").strip()
    header = AgyrHeader(
        magic=magic,
        version=version,
        header_size=hdr_size,
        record_size=rec_size,
        sample_rate_x100=fields[4],
        start_mono_us=fields[5],
        lens_model=lens_str,
        mov_size_req=fields[7],
        frate_req=fields[8],
        eff_apsc=fields[9],
        ibis_movie=fields[10],
        manual_flen_mm=fields[11],
        flags=fields[12],
        reserved=fields[13],
    )

    payload_bytes = max(0, len(data) - hdr_size)
    n_valid = payload_bytes // rec_size
    tail_bytes = payload_bytes % rec_size

    samples: list[AgyrSample] = []
    dropped = 0
    roll_sat = 0
    events: list[int] = []
    prev_widx: int | None = None
    prev_us: int | None = None
    nominal_dt_us = int(round(1_000_000.0 / max(header.sample_rate_hz, 1.0)))

    for i in range(n_valid):
        off = hdr_size + i * rec_size
        s = AgyrSample(*_SMP_STRUCT.unpack_from(data, off))

        if prev_widx is not None and prev_us is not None:
            w_step = (s.widx - prev_widx) & 0xF
            dt_us = s.monotonic_us - prev_us
            # Only flag true ring overrun (skipped slot or >250ms stall across 16-slot ring)
            if (w_step != 1) or (dt_us > 250_000):
                s.flags |= SMP_FLAG_DROPPED
                dropped += 1
            else:
                s.flags &= ~SMP_FLAG_DROPPED
        elif s.flags & SMP_FLAG_DROPPED:
            dropped += 1

        if abs(s.gz) >= ROLL_SAT_THRESHOLD or (s.flags & SMP_FLAG_ROLL_SAT):
            s.flags |= SMP_FLAG_ROLL_SAT
            roll_sat += 1

        if s.flags & SMP_FLAG_EVENT:
            events.append(i)

        samples.append(s)
        prev_widx = s.widx
        prev_us = s.monotonic_us

    # Synthesize uniform 60.00 Hz timestamps when raw batches shared a jiffy wakeup
    # while preserving real gaps whenever a drop was flagged.
    nom_dt = 1_000_000.0 / max(header.sample_rate_hz, 1.0)
    if samples:
        base_t = samples[0].monotonic_us
        for idx in range(1, len(samples)):
            if not (samples[idx].flags & SMP_FLAG_DROPPED):
                expected = base_t + int(round(idx * nom_dt))
                if samples[idx].monotonic_us <= samples[idx - 1].monotonic_us:
                    samples[idx].monotonic_us = expected

    # Auto-detect active IBIS from physical Hall sensor excursion (>120 LSB span)
    if samples and not header.ibis_movie:
        hp_span = max(s.hall_p for s in samples) - min(s.hall_p for s in samples)
        hy_span = max(s.hall_y for s in samples) - min(s.hall_y for s in samples)
        if hp_span > 120 or hy_span > 120:
            header.ibis_movie = 1

    return AgyrParseResult(
        header=header,
        samples=samples,
        truncated_tail_bytes=tail_bytes,
        dropped_slot_events=dropped,
        roll_sat_count=roll_sat,
        event_indices=events,
    )


def parse_agyr(path: Path) -> AgyrParseResult:
    return parse_agyr_bytes(path.read_bytes())


def estimate_zero_bias(samples: Sequence[AgyrSample], win: int = 30) -> tuple[float, float, float]:
    """Find quietest stillness window (0.5 s @ 60 Hz) to refine gyro resting zero-bias."""
    if len(samples) < win:
        return (DEFAULT_BIAS_X, DEFAULT_BIAS_Y, DEFAULT_BIAS_Z)

    best_span = 1e18
    best_bias = (DEFAULT_BIAS_X, DEFAULT_BIAS_Y, DEFAULT_BIAS_Z)
    for i in range(0, len(samples) - win + 1, max(1, win // 3)):
        chunk = samples[i : i + win]
        xs = [c.gx_c for c in chunk]
        ys = [c.gy_c for c in chunk]
        zs = [c.gz for c in chunk]
        span = (max(xs) - min(xs)) + (max(ys) - min(ys)) + (max(zs) - min(zs))
        if span < best_span:
            best_span = span
            best_bias = (sum(xs) / win, sum(ys) / win, sum(zs) / win)

    # Reject if no sufficiently still segment existed (handheld start-to-end)
    if best_span > 220:
        return (DEFAULT_BIAS_X, DEFAULT_BIAS_Y, DEFAULT_BIAS_Z)
    return best_bias


def interpolate_roll_saturation(gz_deg: list[float], sat_flags: Sequence[bool]) -> list[float]:
    """Linearly interpolate Roll samples flagged as saturated to suppress rail spikes."""
    out = list(gz_deg)
    n = len(out)
    i = 0
    while i < n:
        if not sat_flags[i]:
            i += 1
            continue
        start = i
        while i < n and sat_flags[i]:
            i += 1
        end = i  # exclusive
        left = start - 1
        right = end
        if left >= 0 and right < n:
            v0, v1 = out[left], out[right]
            span = right - left
            for k in range(start, end):
                t = (k - left) / span
                out[k] = v0 + (v1 - v0) * t
        elif left >= 0:
            for k in range(start, end):
                out[k] = out[left]
        elif right < n:
            for k in range(start, end):
                out[k] = out[right]
    return out


def smooth_focal_length_mm(
    fl_mm: Sequence[float],
    lag_samples: int = 0,
    window: int = 5,
) -> list[float]:
    """Shift focal length by measured encoder lag and apply symmetric moving average."""
    n = len(fl_mm)
    if n == 0:
        return []
    shifted = [fl_mm[min(n - 1, max(0, i + lag_samples))] for i in range(n)]
    if window <= 1:
        return shifted
    half = window // 2
    out: list[float] = []
    for i in range(n):
        lo = max(0, i - half)
        hi = min(n, i + half + 1)
        out.append(sum(shifted[lo:hi]) / (hi - lo))
    return out


def build_lens_params_and_positions(
    res: AgyrParseResult,
    focal_lag_samples: int = 0,
    sync_offset_ms: float = 0.0,
) -> tuple[dict[str, dict], dict[str, float], float, float, float]:
    """Build exact Gyroflow v1.7.1 FileMetadata lens_params & lens_positions dicts.

    Matches gyroflow/src/core/gyro_source/file_metadata.rs LensParams::has_geometry() == true:
      - focal_length (mm)
      - pixel_pitch (nm, nm)
      - sensor_size_px (w, h)
      - capture_area_origin (0.0, 0.0)
      - capture_area_size (w, h)
      - pixel_focal_length (fx, fy)
      - principal_point (cx, cy)
    """
    hdr = res.header
    w, h = hdr.frame_dims
    sensor_w = hdr.sensor_width_mm
    pitch_nm = int(round((sensor_w * 1_000_000.0) / w))

    raw_fls = [
        (s.flen_01mm / 10.0) if s.flen_01mm > 0 else float(hdr.manual_flen_mm or 35.0)
        for s in res.samples
    ]
    smooth_fls = smooth_focal_length_mm(raw_fls, lag_samples=focal_lag_samples, window=5)
    fl_init = smooth_fls[0] if smooth_fls else float(hdr.manual_flen_mm or 35.0)
    fl_min = min(smooth_fls) if smooth_fls else fl_init
    fl_max = max(smooth_fls) if smooth_fls else fl_init

    t0_us = res.samples[0].monotonic_us if res.samples else hdr.start_mono_us
    shift_us = int(round(sync_offset_ms * 1000.0))
    lens_params: dict[str, dict] = {}
    lens_positions: dict[str, float] = {}
    last_fl_emitted: float | None = None
    for idx, (s, fl) in enumerate(zip(res.samples, smooth_fls)):
        if (
            last_fl_emitted is None
            or idx == len(res.samples) - 1
            or abs(fl - last_fl_emitted) >= 0.05
        ):
            ts_us = max(0, int(s.monotonic_us - t0_us) + shift_us)
            px_f = round((fl / sensor_w) * w, 3)
            fl_r = round(fl, 3)
            key = str(ts_us)
            lens_params[key] = {
                "focal_length": fl_r,
                "pixel_pitch": [pitch_nm, pitch_nm],
                "sensor_size_px": [w, h],
                "capture_area_origin": [0.0, 0.0],
                "capture_area_size": [float(w), float(h)],
                "pixel_focal_length": [px_f, px_f],
                "principal_point": [w / 2.0, h / 2.0],
                "distortion_coefficients": [],
            }
            lens_positions[key] = fl_r
            last_fl_emitted = fl

    return lens_params, lens_positions, fl_init, fl_min, fl_max


def build_calibration_data(res: AgyrParseResult, fl_init: float) -> dict:
    """Build Gyroflow v1.7.1 calibration_data block matching native schema."""
    hdr = res.header
    w, h = hdr.frame_dims
    fx_init = round((fl_init / hdr.sensor_width_mm) * w, 3)
    lens_label = hdr.lens_model or "Unknown E-Mount Lens"
    crop_tag = "S35" if hdr.is_apsc else "FF"
    mode_tag = "4K" if hdr.is_4k else "1080p"
    return {
        "name": f"Sony ILCE-7RM3 | {lens_label} | {fl_init:.1f}mm {crop_tag} {mode_tag}",
        "calibrated_by": "a7r3-gyroflow-v2.0",
        "camera_brand": "Sony",
        "camera_model": "ILCE-7RM3",
        "lens_model": lens_label,
        "camera_setting": f"{crop_tag} {mode_tag} {fl_init:.1f}mm {'IBIS_ON' if hdr.ibis_movie else 'IBIS_OFF'}",
        "calib_dimension": {"w": w, "h": h},
        "orig_dimension": {"w": w, "h": h},
        "frame_readout_time": hdr.readout_ms,
        "frame_readout_direction": "TopToBottom",
        "fisheye_params": {
            "RMS_error": 0.0,
            "camera_matrix": [
                [fx_init, 0.0, w / 2.0],
                [0.0, fx_init, h / 2.0],
                [0.0, 0.0, 1.0],
            ],
            "distortion_coeffs": [0.0, 0.0, 0.0, 0.0],
        },
        "focal_length": round(fl_init, 2),
        "crop_factor": 1.53 if hdr.is_apsc else 1.0,
    }


def inject_v2_metadata_into_synced_project(
    synced_proj: dict,
    res: AgyrParseResult,
    focal_lag_samples: int = 0,
) -> dict:
    """Patch a Gyroflow-synced v4 project with exact dynamic lens_params, lens_positions & readout."""
    offsets = synced_proj.get("offsets") or {}
    if isinstance(offsets, dict) and offsets:
        vals = [float(v) for v in offsets.values()]
        mean_off_ms = sum(vals) / len(vals)
    else:
        mean_off_ms = 0.0

    lens_params, lens_positions, fl_init, fl_min, fl_max = build_lens_params_and_positions(
        res, focal_lag_samples=focal_lag_samples, sync_offset_ms=mean_off_ms
    )
    cal = build_calibration_data(res, fl_init)

    if isinstance(synced_proj.get("calibration_data"), dict):
        synced_proj["calibration_data"].update(cal)
    else:
        synced_proj["calibration_data"] = cal

    stab = synced_proj.setdefault("stabilization", {})
    stab["frame_readout_time"] = res.header.readout_ms
    stab["frame_readout_direction"] = "TopToBottom"
    if (fl_max - fl_min) >= 0.5:
        stab["focal_length_smoothing_enabled"] = True

    gs = synced_proj.setdefault("gyro_source", {})
    fm = gs.setdefault("file_metadata", {})
    fm["frame_readout_time"] = res.header.readout_ms
    fm["frame_readout_direction"] = "TopToBottom"
    fm["lens_params"] = lens_params
    fm["lens_positions"] = lens_positions
    add = fm.setdefault("additional_data", {})
    if isinstance(add, dict):
        add["agyr_version"] = res.header.version
        add["focal_range_mm"] = [round(fl_min, 2), round(fl_max, 2)]
        add["ibis_active"] = bool(res.header.ibis_movie)
        add["dropped_slot_events"] = res.dropped_slot_events
        add["roll_sat_count"] = res.roll_sat_count
        add["event_indices"] = res.event_indices
    return synced_proj


def build_gyroflow_v4_project(
    res: AgyrParseResult,
    video_path: str = "",
    gcsv_path: str = "",
    focal_lag_samples: int = 0,
    ibis_kx: float = 0.0,
    ibis_ky: float = 0.0,
) -> dict:
    """Build a standalone Gyroflow v1.7.1 v4 JSON preset/project with dynamic lens_params."""
    hdr = res.header
    lens_params, lens_positions, fl_init, fl_min, fl_max = build_lens_params_and_positions(
        res, focal_lag_samples=focal_lag_samples, sync_offset_ms=0.0
    )
    cal = build_calibration_data(res, fl_init)

    proj: dict = {
        "title": "Gyroflow data file",
        "version": 4,
        "videofile": video_path,
        "calibration_data": cal,
        "stabilization": {
            "frame_readout_time": hdr.readout_ms,
            "frame_readout_direction": "TopToBottom",
            "focal_length_smoothing_enabled": (fl_max - fl_min) >= 0.5,
        },
        "gyro_source": {
            "filepath": gcsv_path,
            "lpf": 0.0,
            "rotation": [0.0, 0.0, 0.0],
            "gyro_bias": [0.0, 0.0, 0.0],
            "integration_method": 2,
            "file_metadata": {
                "frame_readout_time": hdr.readout_ms,
                "frame_readout_direction": "TopToBottom",
                "lens_params": lens_params,
                "lens_positions": lens_positions,
                "additional_data": {
                    "agyr_version": hdr.version,
                    "focal_range_mm": [round(fl_min, 2), round(fl_max, 2)],
                    "ibis_active": bool(hdr.ibis_movie),
                    "ibis_calib_k": [ibis_kx, ibis_ky],
                    "dropped_slot_events": res.dropped_slot_events,
                    "roll_sat_count": res.roll_sat_count,
                    "event_indices": res.event_indices,
                },
            },
        },
        "synchronization": {
            "do_autosync": True,
            "auto_sync_points": True,
            "max_sync_points": 5,
            "initial_offset": -0.5,
            "search_size": 1.5,
            "time_per_syncpoint": 1.5,
            "every_nth_frame": 1,
            "of_method": 2,
            "offset_method": 3,
        },
    }
    return proj


def export_compat_gcsv(
    res: AgyrParseResult,
    out_path: Path,
    enable_fine_fusion: bool = False,
    fine_lo_rad: float = 0.012,
    fine_hi_rad: float = 0.022,
    enable_ibis_hall_comp: bool = False,
    ibis_pitch_mm_per_lsb: float = A7R3_IBIS_PITCH_MM_PER_LSB,
    ibis_yaw_mm_per_lsb: float = A7R3_IBIS_YAW_MM_PER_LSB,
) -> Path:
    """Export backwards-compatible 60 Hz Gyroflow GCSV (exact A7R3 yxz orientation & 0.000100 rad/s/cnt)."""
    hdr = res.header
    bx, by, bz = estimate_zero_bias(res.samples)
    gx_rad: list[float] = []
    gy_rad: list[float] = []
    gz_rad: list[float] = []
    sat_flags: list[bool] = []
    n_smp = len(res.samples)
    nom_rate = hdr.sample_rate_hz if hdr.sample_rate_hz > 1.0 else 60.0
    use_hall = enable_ibis_hall_comp and bool(hdr.ibis_movie) and n_smp >= 3
    fl_default = float(hdr.manual_flen_mm) if hdr.manual_flen_mm >= 8 else 50.0

    for idx, s in enumerate(res.samples):
        wx = (s.gx_c - bx) * GYRO_RAD_PER_LSB_XY
        wy = (s.gy_c - by) * GYRO_RAD_PER_LSB_XY
        wz = (s.gz - bz) * GYRO_RAD_PER_LSB_Z

        if use_hall:
            # Central-difference Hall velocity (LSB/s) -> equivalent optical angular rate (rad/s)
            i0 = max(0, idx - 1)
            i1 = min(n_smp - 1, idx + 1)
            dt_s = max((i1 - i0) / nom_rate, 1.0 / nom_rate)
            dhp_dt = (res.samples[i1].hall_p - res.samples[i0].hall_p) / dt_s
            dhy_dt = (res.samples[i1].hall_y - res.samples[i0].hall_y) / dt_s
            fl_mm = (s.flen_01mm / 10.0) if s.flen_01mm >= 50 else fl_default
            wx += (ibis_pitch_mm_per_lsb / fl_mm) * dhp_dt
            wy += (ibis_yaw_mm_per_lsb / fl_mm) * dhy_dt

        if enable_fine_fusion:
            wx_f = (s.gx_f / GYRO_FINE_GAIN_X) * GYRO_RAD_PER_LSB_XY
            wy_f = (s.gy_f / GYRO_FINE_GAIN_Y) * GYRO_RAD_PER_LSB_XY
            for val_c, val_f, target in ((wx, wx_f, "x"), (wy, wy_f, "y")):
                mag = abs(val_c)
                if mag <= fine_lo_rad:
                    alpha = 1.0
                elif mag >= fine_hi_rad:
                    alpha = 0.0
                else:
                    alpha = 1.0 - (mag - fine_lo_rad) / (fine_hi_rad - fine_lo_rad)
                fused = alpha * val_f + (1.0 - alpha) * val_c
                if target == "x":
                    wx = fused
                else:
                    wy = fused

        gx_rad.append(wx)
        gy_rad.append(wy)
        gz_rad.append(wz)
        sat_flags.append(bool(s.flags & SMP_FLAG_ROLL_SAT))

    gz_rad = interpolate_roll_saturation(gz_rad, sat_flags)

    # Uniform gscale = 0.000100 rad/s/cnt matching a7r3_gyro_rec.c exactly
    t0_us = res.samples[0].monotonic_us if res.samples else hdr.start_mono_us
    gscale_rad = 0.000100

    lines = [
        "GYROFLOW IMU LOG",
        "version,1.3",
        "id,sony_ilce_7rm3_fw310_bonobo60",
        "orientation,yxz",
        f"note,{hdr.lens_model or 'A7R3'} agyr-v2",
        "tscale,0.000001",
        f"gscale,{gscale_rad:.6f}",
        f"ascale,{ACCEL_G_PER_LSB:.8f}",
        "t,gx,gy,gz,ax,ay,az",
    ]
    for s, wx, wy, wz in zip(res.samples, gx_rad, gy_rad, gz_rad):
        ts = max(0, int(s.monotonic_us - t0_us))
        lines.append(
            f"{ts},{int(round(wx / gscale_rad))},{int(round(wy / gscale_rad))},{int(round(wz / gscale_rad))},"
            f"{s.ax},{s.ay},{s.az}"
        )

    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out_path


def main(argv: Sequence[str] | None = None) -> int:
    import argparse

    ap = argparse.ArgumentParser(description="Inspect and convert A7R3 .agyr v2 telemetry.")
    ap.add_argument("agyr", type=Path, help="Path to .agyr file")
    ap.add_argument("--out-dir", type=Path, default=None, help="Output dir for .GCSV + .gyroflow")
    ap.add_argument("--video", type=str, default="", help="Optional video filename for .gyroflow")
    ap.add_argument("--focal-lag", type=int, default=0, help="Focal encoder lag in samples")
    ap.add_argument("--fine-fusion", action="store_true", help="Enable 5.12x soft fusion (Phase-0 gated)")
    args = ap.parse_args(argv)

    res = parse_agyr(args.agyr)
    h = res.header
    print(
        f"[+] {args.agyr.name}: {len(res.samples)} samples @ {h.sample_rate_hz:.2f} Hz | "
        f"lens={h.lens_model!r} | 4K={h.is_4k} APSC={h.is_apsc} IBIS={bool(h.ibis_movie)} | "
        f"tail_discarded={res.truncated_tail_bytes}B drops={res.dropped_slot_events} "
        f"roll_sat={res.roll_sat_count} events={len(res.event_indices)}"
    )

    if args.out_dir is not None:
        args.out_dir.mkdir(parents=True, exist_ok=True)
        gcsv = export_compat_gcsv(
            res,
            args.out_dir / f"{args.agyr.stem}.GCSV",
            enable_fine_fusion=args.fine_fusion,
        )
        proj = build_gyroflow_v4_project(
            res,
            video_path=args.video,
            gcsv_path=gcsv.name,
            focal_lag_samples=args.focal_lag,
        )
        proj_path = args.out_dir / f"{args.agyr.stem}.gyroflow"
        proj_path.write_text(json.dumps(proj, indent=2), encoding="utf-8")
        print(f"[+] Wrote {gcsv.name} and {proj_path.name} ({len(proj['gyro_source']['file_metadata']['lens_params'])} zoom knots)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
