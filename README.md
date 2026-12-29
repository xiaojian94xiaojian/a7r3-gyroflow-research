<div align="center">

# Sony A7R III Bonobo Gyroscope RE & Gyroflow Toolkit

**Pure-RAM, zero-Flash-write hardware gyroscope reverse engineering, calibration toolchain, and automatic `.GCSV` sidecar logger for Sony A7R III (`ILCE-7RM3`, FW 3.10).**

[![Device](https://img.shields.io/badge/Camera-Sony%20ILCE--7RM3%20(FW%203.10)-black?style=flat-square)](docs/BONOBO_GYRO_RE.md)
[![Runtime](https://img.shields.io/badge/Mode-Pure--RAM%20%7C%20Zero%20Flash%20Write-2ea44f?style=flat-square)](#architecture--data-flow)
[![Output](https://img.shields.io/badge/Telemetry-Gyroflow%20.AGYR%20v2%20%7C%20.GCSV%20v1.3-0969da?style=flat-square)](#gyroflow-workflow)
[![Upstream PR](https://img.shields.io/badge/Tab7%20Menu-PR%20%2331%20%7C%20%2332-8957e5?style=flat-square)](https://github.com/Kevin2651486613/a7r3-ram-extension-menu/pull/32)
[![License](https://img.shields.io/badge/License-GPL--3.0-blue?style=flat-square)](LICENSE)

**English** | [简体中文](README.zh-CN.md)

</div>

---

> [!CAUTION]
> **Safety & Disclaimer**
> Interacting with a camera over USB Service Mode or `/dev/mem` carries inherent risk of malfunction, data loss, or voiding your warranty. Every tool in this repository is designed to be **strictly read-only on `/dev/mem`** (`O_RDONLY` + `PROT_READ`), **pure-RAM (`/tmp_bt`)**, and guarded to **never write to internal Flash/NAND (`/dev/nflash*`)**. Verified exclusively on official **Sony ILCE-7RM3 FW 3.10** (`37113_08.2019110603`). Use at your own risk.

## Overview

Unlike newer Sony Alpha bodies (A7S III, A7 IV, FX3, ZV-E1), the **Sony A7R III (`ILCE-7RM3`)** does not embed gyroscope metadata into `.MP4` files, making post-production stabilization in [Gyroflow](https://gyroflow.xyz/) impossible out of the box.

Through static reverse engineering of the CXD90045 RTOS (`av-cam.bin`) and live read-only `/dev/mem` telemetry verification, this project uncovered the camera's live **60.00 Hz 3-axis physical gyroscope** inside the **Bonobo 5-axis IBIS DSP1** subsystem, calibrated its axes and scale factors against Gyroflow v1.7.1 Vulkan optical flow, and built a standalone pure-RAM daemon that automatically writes matching `\GYRO\Cxxxx.GCSV` files to the SD card during video recording.

If you prefer an in-camera menu toggle inside the native **Tab 7 Extension Menu**, see the upstream integration in [a7r3-ram-extension-menu#31](https://github.com/Kevin2651486613/a7r3-ram-extension-menu/pull/31).

## Key Features

- **Verified Physical 3-Axis Gyroscope & Accelerometer**: Reads the Bonobo 5-axis IBIS **60.00 Hz 16-slot hardware ring buffer (`PA 0x0460C780`)** fed by `BNB3 +0x2A/+0x2C/+0x5C` alongside the 3-axis accelerometer (`BNB1 +0x5A/+0x5C/+0x5E`).
- **3-Axis Optical-Flow Calibration**: Verified exact Gyroflow orientation (`orientation,yxz`) and discovered the A7R3's **3.05× Roll sensor gain difference** (`Pitch/Yaw = 0.001200 rad/s/cnt`, `Roll = 0.000394 rad/s/cnt`), normalized on-camera into a uniform Gyroflow `.GCSV` v1.3 scale (`gscale = 0.000100 rad/s/cnt`).
- **High-Gain Fine Channel Discovery**: Documented the hidden **5.12× high-gain fine Pitch/Yaw channels** (`BNB3 +0x0C/+0x0E`, `r = 0.9804` against coarse channels).
- **Zero-Hook Pure-RAM Auto-Logger (`a7r3_gyro_rec.c`, v2.0)**:
  - Uses **zero `.text` / `.got` / vtable hooks** and coexists cleanly with `a7r3-ram-extension-menu`.
  - Uses cache-coherent read-only **`pread64("/dev/mem")`** (eliminating Linux 3.0.27 non-cached `mmap` divergence) with **0.50 s pre-roll + 0.50 s post-roll**, dynamic Q8 stillness zero-bias tracking, and exact 60.000000 Hz Bresenham timestamps (freestanding integer-only math, zero `libgcc` helpers).
  - Writes lossless binary **`\GYRO\Cxxxx.AGYR`** (`128 B` header + `N × 40 B` samples: per-sample `CLOCK_MONOTONIC` timestamp, live 0.1 mm dynamic zoom focal length, IBIS Hall P/Y displacement, fine gyro raw, Roll saturation & drop flags) alongside backward-compatible **`\GYRO\Cxxxx.GCSV`** and a zero-manual-input **`\GYRO\Cxxxx.gyroflow`** preset without modifying `PRIVATE\M4ROOT\CLIP`.
- **Offline PC Post-Processing Pipeline (`agyr_parser.py` & `batch_gyroflow.py`, v2.0)**:
  - Reconstructs full Gyroflow v4 dynamic zoom `file_metadata.lens_params` + `lens_positions` knots (verified `0.0 ms` encoder lag, 444/444 knots retained in Gyroflow v1.7.1).
  - Detects physical IBIS activity via Hall excursion (`span > 120`) and supports Hall velocity compensation (`~27%` optical-flow residual RMS reduction on 75 mm IBIS-ON footage).

## Architecture & Data Flow

```mermaid
flowchart LR
    DSP["Bonobo 5-Axis IBIS DSP1"] -->|"60.00 Hz Sync"| RING["16-Slot Ring Buffer<br/>PA 0x0460C780"]
    DSP -->|"Accel Registers"| ACC["BNB1 +0x5A/5C/5E<br/>PA 0x040C364A"]
    RING -->|"Read-Only /dev/mem"| SAMPLER["Pure-RAM Logger<br/>a7r3_gyro_rec.so"]
    ACC -->|"Read-Only /dev/mem"| SAMPLER
    SAMPLER -->|"Q8 Bias + 3.05x Roll Norm<br/>0.5s Pre/Post-Roll"| GCSV["SD Card<br/>/GYRO/Cxxxx.GCSV"]
    GCSV -->|"Pair with Cxxxx.MP4"| GF["Gyroflow v1.7+"]
```

## Verified Hardware Sensor Map (FW 3.10)

RTOS virtual addresses map to Linux `/dev/mem` physical addresses via `PA = VA - 0x60000000`.

| Channel / Subsystem | `av-cam.bin` VA | `/dev/mem` PA | Format & Verified Calibration |
| :--- | :--- | :--- | :--- |
| **Bonobo 16-Slot 60 Hz Gyro Ring** | `0x6460C780` | `0x0460C780` | `u16 LE widx (0..15)`; `+8 + slot*20`: `s16 LE gx, gy, gz`, `u16 LE flen_mm` (`0` in USB sleep) |
| **Live Focal Length (0.1 mm)** | `0x646117AE` | `0x046117AE` | `u16 LE` live electronic lens focal length in `0.1 mm` (e.g. `750` = `75.0 mm`) |
| **Live EXIF Lens Model** | `0x64655C81` | `0x04655C81` | NUL-terminated ASCII string (e.g. `"E 28-75mm F2.8-2.8"`) |
| **Camera Context (`cam_ctx`)** | `0x645F7FF0` | `0x045F7FF0` | `+0x20` `mov_size` (`4`=4K), `+0x1E4` `eff_apsc` (`0`=FF/`1`=S35), `+0x820` movie IBIS ON/OFF |
| **Pitch Gyro (Coarse)** | `0x640C371A` | `0x040C371A` (`BNB3+0x2A`) | `BE s16`, `0.001200 rad/s/cnt` (`0.06875 °/s/cnt`, `±130 °/s`) |
| **Yaw Gyro (Coarse)** | `0x640C371C` | `0x040C371C` (`BNB3+0x2C`) | `BE s16`, `0.001200 rad/s/cnt` (`0.06875 °/s/cnt`, `±130 °/s`) |
| **Roll Gyro (Dedicated)** | `0x640C374C` | `0x040C374C` (`BNB3+0x5C`) | `BE s16`, `0.000394 rad/s/cnt` (`0.02257 °/s/cnt`, `±50 °/s`, 3.05× gain) |
| **Pitch / Yaw Fine Gyro (5.12×)** | `0x640C36FC/FE` | `0x040C36FC/FE` (`BNB3+0x0C/0E`) | `BE s16`, `r = 0.9804` linear correlation with coarse Pitch/Yaw |
| **3-Axis Accelerometer** | `0x640C364A..4F` | `0x040C364A` (`BNB1+0x5A/5C/5E`) | `BE s16`, `1g ≈ 16384` (`ascale = 0.00006104`) |
| **IBIS Hall Position** | `0x640C3708/0A` | `0x040C3708` (`BNB3+0x18/1A`) | `BE u16`, centered at `0x8000` (`agus_pos(P/Y)`) |
| **`ACTSENS_R_I` (6-Axis SPI IMU)** | `0x6439A404` | `0x0439A404` | **Disabled on A7R3** (`+0xC6 GUARD == 0`) |

## Calibration & Real-Camera Verification

### 1. Gyroflow v1.7.1 Vulkan Optical-Flow 3×3 Cross-Check

Validated against Gyroflow's optical-flow reference (`--ignore-file-motion`) on a 27.53 s 4K `29.97p` clip with `orientation,yxz`:

| Axis | Correlation (`r`) | Scale Ratio (`gcsv / optical-flow`) | Calibrated Sensitivity |
| :--- | :---: | :---: | :--- |
| **Pitch (`gx`)** | `+0.9046` | `+1.023` | `0.001200 rad/s/cnt` (`0.06875 °/s/cnt`) |
| **Yaw (`gy`)** | `+0.9617` | `+0.991` | `0.001200 rad/s/cnt` (`0.06875 °/s/cnt`) |
| **Roll (`gz`)** | `+0.9330` | `+1.000` | `0.000394 rad/s/cnt` (`0.02257 °/s/cnt`) |

### 2. End-to-End 4K Multi-Clip Auto-Recording Test

Verified on a stock **ILCE-7RM3 FW 3.10** (in-camera IBIS OFF) across 3 consecutive 4K XAVC S recordings:

| Clip | Auto-Generated Sidecar | Samples (60 Hz) | Gyroflow v1.7.1 Auto-Sync |
| :--- | :--- | :---: | :--- |
| `C0009.MP4` | `\GYRO\C0009.GCSV` | `979` | Converged in **4.98 s** (`-110.19 ms` @ 5.86 s, `-104.86 ms` @ 11.19 s; **5.3 ms** drift) |
| `C0010.MP4` | `\GYRO\C0010.GCSV` | `1,427` | Paired automatically |
| `C0011.MP4` | `\GYRO\C0011.GCSV` | `1,083` | Paired automatically |
| `C0012.MP4` (v1.2 @ 75mm) | `\GYRO\C0012.GCSV` + `.gyroflow` | `520` | Auto-read `75.0 mm` (`fx = 8022.28`), `24.5 ms` RS; zero-input sync `-93.03 ms` |
| `C0015.MP4` (v2.0 28→75→28mm) | `\GYRO\C0015.AGYR` + `.GCSV` + `.gyroflow` | `1,200` | `0.0 ms` zoom lag; Gyroflow v1.7.1 retained **444/444** dynamic `LensParams` knots, 3-pt spread **3.32 ms** |
| `C0016.MP4` (v2.0 75mm IBIS ON) | `\GYRO\C0016.AGYR` + `.GCSV` + `.gyroflow` | `809` | Physical Hall excursion `±2100`; Hall velocity compensation reduced residual RMS by **26.8% / 27.1%** |

## Repository Structure

```text
a7r3-gyroflow-research/
├── README.md                          # English documentation
├── README.zh-CN.md                    # Simplified Chinese documentation
├── CREDITS.md                         # Acknowledgments & third-party licenses
├── LICENSE                            # GNU GPL v3.0
├── docs/
│   ├── BONOBO_GYRO_RE.md              # Full reverse engineering report (English)
│   └── BONOBO_GYRO_RE.zh-CN.md        # Full reverse engineering report (Chinese)
├── src/
│   ├── gyro_probe/
│   │   ├── gyro_hz_bench.c            # 1 kHz read-only /dev/mem cadence benchmark
│   │   ├── gyro_mem_probe.c           # Auto-triggered 60 Hz 3-axis calibration capture probe
│   │   └── gyro_phase0_probe.c        # pread64 Phase-0 calibration probe (zoom sweep / rate / fine channel)
│   └── gyro_rec/
│       ├── a7r3_agyr_fmt.h            # Canonical 128 B header + 40 B sample .AGYR v2 binary schema
│       └── a7r3_gyro_rec.c            # Standalone pure-RAM auto .AGYR + .GCSV + .gyroflow logger (v2.0)
├── tests/
│   └── test_agyr_parser.py            # Offline unit tests (round-trip, tail-truncation recovery, v4 export)
└── tools/
    ├── agyr_parser.py                 # .AGYR v2 binary parser, drop/saturation repair, Gyroflow v4 exporter
    ├── analyze_ibis_gyro.py           # Static av-cam.bin xref finder (Capstone)
    ├── calibrate_v2_params.py         # Optical-flow zoom lag & IBIS Hall gain fitting script
    ├── probe_gyro_live.py             # Build / arm / fetch live /dev/mem probe
    ├── run_phase0_cal.py              # Phase-0 hardware calibration experiment runner
    ├── deploy_gyro_rec.py             # Build / pure-RAM inject / status / stop standalone logger
    ├── read_sd_exfat_ro.py            # Strictly read-only exFAT reader over USB Service Terminal
    ├── batch_gyroflow.py              # One-click SD card pairing, .AGYR v2 patching & batch Gyroflow CLI sync
    └── verify_gyro_optical_flow.py    # Pure ffmpeg + numpy 2D FFT optical-flow verifier
```

## Getting Started

### Prerequisites

1. Clone [a7r3-ram-extension-menu](https://github.com/Kevin2651486613/a7r3-ram-extension-menu) (provides the freestanding `a7r3_sys` headers and pure-RAM `deploy_ram.py` loader).
2. Extract your own **ILCE-7RM3 FW 3.10** `/lib` libraries (`libc-2.11.2.so`, `libdl-2.11.2.so`, `libpthread-2.11.2.so`).
3. Install an ARMv7-A toolchain (`clang` + `ld.lld` on Linux or Windows WSL2) and Python 3.9+.

Set the two environment variables pointing to your local directories:

```bash
export A7R3_EXT_MENU_DIR=/path/to/a7r3-ram-extension-menu
export A7R3_FW_LIB_DIR=/path/to/a7r3_fw310_libs
```

### Build & Pure-RAM Inject

```bash
# 1. Cross-compile the standalone ARMv7-A pure-RAM logger (.so)
python tools/deploy_gyro_rec.py --build

# 2. Connect A7R3 in USB Service Mode and inject into running im.elf (RAM only)
python tools/deploy_gyro_rec.py --inject

# 3. Unplug USB, turn OFF in-camera SteadyShot (IBIS), and shoot video normally.
#    Each finished clip automatically saves /GYRO/Cxxxx.GCSV on the SD card.

# 4. Inspect runtime status or cleanly stop the logger
python tools/deploy_gyro_rec.py --status
python tools/deploy_gyro_rec.py --stop
```

## Gyroflow Workflow

### One-Click Batch Sync (v1.2 — Zero Manual Input)

```bash
# Inspect all paired clips and auto-captured lens/focal metadata on your SD card
python tools/batch_gyroflow.py F:\

# Batch auto-sync every clip using the on-camera Cxxxx.gyroflow preset (readout time + camera matrix pre-filled)
python tools/batch_gyroflow.py F:\ --sync --out D:\a7r3_synced --gyroflow /path/to/Gyroflow
```

### Manual GUI Import

1. Copy `PRIVATE/M4ROOT/CLIP/Cxxxx.MP4`, `GYRO/Cxxxx.GCSV`, and `GYRO/Cxxxx.gyroflow` from your SD card.
2. Open `Cxxxx.MP4` in **Gyroflow v1.7+**, load `Cxxxx.GCSV` under **Motion Data**, then drag `Cxxxx.gyroflow` onto the window to auto-apply the exact rolling shutter readout time (`24.5 ms` 4K FF / `16.0 ms` 4K S35 / `13.6 ms` 1080p FF / `6.1 ms` 1080p S35) and analytical focal-length camera matrix.
3. Click **Auto Sync** — Gyroflow locks onto the 60 Hz Bonobo stream within seconds.
4. **Recommended Shooting Tip**: Turn **OFF** in-camera IBIS (**SteadyShot**) when shooting for Gyroflow so sensor-shift compensation does not fight the physical gyro motion.

## Documentation

- [Bonobo 5-Axis IBIS Gyroscope Reverse Engineering Report (English)](docs/BONOBO_GYRO_RE.md)
- [Bonobo 五轴防抖陀螺仪逆向与标定报告（简体中文）](docs/BONOBO_GYRO_RE.zh-CN.md)

## Acknowledgments & License

Built on top of the open-source work of the Sony camera reverse-engineering and Gyroflow communities — see [CREDITS.md](CREDITS.md) for full attributions.

Licensed under the **GNU General Public License v3.0** — see [LICENSE](LICENSE) for details.
