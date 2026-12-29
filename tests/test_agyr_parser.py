#!/usr/bin/env python3
"""Phase 0 Experiment D: Offline unit tests for .agyr v2.0 truncation recovery & v4 JSON export."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import agyr_parser as ap  # noqa: E402


def make_fixture(n: int = 120) -> tuple[ap.AgyrHeader, list[ap.AgyrSample]]:
    hdr = ap.AgyrHeader(
        magic=ap.AGYR_MAGIC,
        version=ap.AGYR_VERSION,
        header_size=ap.AGYR_HEADER_SIZE,
        record_size=ap.AGYR_RECORD_SIZE,
        sample_rate_x100=6000,
        start_mono_us=1_000_000,
        lens_model="E 28-75mm F2.8-2.8",
        mov_size_req=4,
        frate_req=1,
        eff_apsc=0,
        ibis_movie=0,
        manual_flen_mm=28,
        flags=ap.HDR_FLAG_HALL_LE | ap.HDR_FLAG_PREROLL | ap.HDR_FLAG_PREAD64,
    )
    samples: list[ap.AgyrSample] = []
    for i in range(n):
        # Smooth zoom ramp from 28.0 mm to 75.0 mm across the clip
        fl10 = 280 + int((750 - 280) * i / max(1, n - 1))
        flags = 0
        gz = 1907 + (i % 5)
        if 40 <= i <= 42:
            gz = 32767  # simulated Roll rail saturation
            flags |= ap.SMP_FLAG_ROLL_SAT
        if i == 60:
            flags |= ap.SMP_FLAG_EVENT
        samples.append(
            ap.AgyrSample(
                monotonic_us=1_000_000 + i * 16_667,
                widx=i & 0xF,
                flags=flags,
                gx_c=-26 + (i % 3),
                gy_c=29 - (i % 3),
                gz=gz,
                gx_f=0,
                gy_f=0,
                ax=100,
                ay=-200,
                az=16300,
                hall_p=-120 + i,
                hall_y=85 - i,
                flen_01mm=fl10,
            )
        )
    return hdr, samples


class TestAgyrExperimentD(unittest.TestCase):
    def test_exact_roundtrip(self) -> None:
        hdr, samples = make_fixture(120)
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "C0099.agyr"
            written = ap.write_agyr(p, hdr, samples)
            self.assertEqual(written, 128 + 120 * 40)
            res = ap.parse_agyr(p)
            self.assertEqual(len(res.samples), 120)
            self.assertEqual(res.truncated_tail_bytes, 0)
            self.assertEqual(res.dropped_slot_events, 0)
            self.assertEqual(res.roll_sat_count, 3)
            self.assertEqual(res.event_indices, [60])
            self.assertEqual(res.header.lens_model, "E 28-75mm F2.8-2.8")
            self.assertEqual(res.samples[0].flen_01mm, 280)
            self.assertEqual(res.samples[-1].flen_01mm, 750)

    def test_arbitrary_tail_truncation_recovery(self) -> None:
        """Experiment D core: simulate abrupt power loss / card full at arbitrary byte boundaries."""
        hdr, samples = make_fixture(100)
        raw = hdr.pack() + b"".join(s.pack() for s in samples)

        # Header-only -> 0 valid samples, no crash
        r0 = ap.parse_agyr_bytes(raw[:128])
        self.assertEqual(len(r0.samples), 0)
        self.assertEqual(r0.truncated_tail_bytes, 0)

        # Header + partial 1st record (15 bytes) -> 0 valid samples, 15 tail bytes discarded
        r1 = ap.parse_agyr_bytes(raw[: 128 + 15])
        self.assertEqual(len(r1.samples), 0)
        self.assertEqual(r1.truncated_tail_bytes, 15)

        # Mid-recording truncation: 57 complete samples + 19 partial bytes
        cut = 128 + 57 * 40 + 19
        r_mid = ap.parse_agyr_bytes(raw[:cut])
        self.assertEqual(len(r_mid.samples), 57)
        self.assertEqual(r_mid.truncated_tail_bytes, 19)
        self.assertEqual(r_mid.samples[-1].widx, 56 & 0xF)
        self.assertEqual(r_mid.samples[-1].monotonic_us, samples[56].monotonic_us)

        # Too short for header -> ValueError
        with self.assertRaises(ValueError):
            ap.parse_agyr_bytes(raw[:64])

        # Corrupt magic -> ValueError
        with self.assertRaises(ValueError):
            ap.parse_agyr_bytes(b"BADMAGIC" + raw[8:])

    def test_dropped_slot_and_roll_saturation_interpolation(self) -> None:
        hdr, samples = make_fixture(80)
        # Inject a 3-slot gap at index 25
        samples[25].widx = (samples[24].widx + 4) & 0xF
        samples[25].monotonic_us = samples[24].monotonic_us + 66_668
        raw = hdr.pack() + b"".join(s.pack() for s in samples)
        res = ap.parse_agyr_bytes(raw)
        self.assertGreaterEqual(res.dropped_slot_events, 1)
        self.assertTrue(res.samples[25].flags & ap.SMP_FLAG_DROPPED)

        # Verify Roll saturation interpolation replaces the 32767 rail spike smoothly
        with tempfile.TemporaryDirectory() as td:
            gcsv_path = ap.export_compat_gcsv(res, Path(td) / "C0099.GCSV")
            rows = [
                line.split(",")
                for line in gcsv_path.read_text(encoding="utf-8").splitlines()
                if line and line[0].isdigit()
            ]
            self.assertEqual(len(rows), 80)
            # Sample 41 was saturated at 32767 -> interpolated gz should be near 0 deg/s, NOT ~40000 mdeg/s
            gz_41_mdeg = abs(int(rows[41][3]))
            self.assertLess(gz_41_mdeg, 500)

    def test_gyroflow_v4_dynamic_zoom_and_ibis_export(self) -> None:
        hdr, samples = make_fixture(120)
        raw = hdr.pack() + b"".join(s.pack() for s in samples)
        res = ap.parse_agyr_bytes(raw)
        proj = ap.build_gyroflow_v4_project(
            res,
            video_path="C0099.MP4",
            gcsv_path="C0099.GCSV",
            focal_lag_samples=2,
            ibis_kx=0.0001,
            ibis_ky=-0.0001,
        )
        self.assertEqual(proj["version"], 4)
        self.assertEqual(proj["calibration_data"]["frame_readout_time"], 24.5)
        fm = proj["gyro_source"]["file_metadata"]
        self.assertGreater(len(fm["lens_params"]), 20)
        self.assertEqual(len(fm["lens_positions"]), len(fm["lens_params"]))
        first_lp = next(iter(fm["lens_params"].values()))
        self.assertIn("pixel_pitch", first_lp)
        self.assertIn("capture_area_size", first_lp)
        self.assertIsInstance(first_lp["pixel_focal_length"], list)
        first_fl = first_lp["focal_length"]
        last_fl = list(fm["lens_params"].values())[-1]["focal_length"]
        self.assertAlmostEqual(first_fl, 28.8, delta=1.5)
        self.assertAlmostEqual(last_fl, 74.5, delta=1.5)
        # Ensure clean JSON serialization
        encoded = json.dumps(proj)
        self.assertIn("lens_params", encoded)


if __name__ == "__main__":
    unittest.main(verbosity=2)
