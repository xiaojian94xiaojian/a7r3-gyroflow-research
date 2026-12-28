# Sony A7R III (ILCE-7RM3, FW 3.10) Bonobo 5-Axis IBIS Gyroscope Reverse Engineering & Gyroflow `.GCSV` Toolkit

> **Pure-RAM, Zero-Flash-Write** hardware gyroscope reverse engineering, calibration toolchain, and standalone automatic **Gyroflow v1.3 `.GCSV`** sidecar logger for the **Sony A7R III (`ILCE-7RM3`, official FW 3.10 / build `37113_08.2019110603`)**.

> [!CAUTION]
> Interacting with a camera via USB Service Mode or `/dev/mem` carries inherent risk of camera malfunction, data loss, or voiding warranty. All tools in this repository are strictly **read-only on `/dev/mem`** (`O_RDONLY` + `PROT_READ`), **pure-RAM (`/tmp_bt`)**, and guarded to **never write to internal Flash/NAND (`/dev/nflash*`)**. Use strictly on ILCE-7RM3 FW 3.10 at your own risk.

---

## Highlights / 核心成果

- **First verified hardware 3-axis gyroscope path on A7R3**: Located the live **60.00 Hz 16-slot hardware ring buffer (`PA 0x0460C780`)** fed by the Bonobo 5-axis IBIS DSP1 (`BNB3 +0x2A/+0x2C/+0x5C`) plus live 3-axis accelerometer (`BNB1 +0x5A/+0x5C/+0x5E`).
- **Optical-flow & Gyroflow v1.7.1 3×3 calibrated**:
  - Verified exact Gyroflow orientation: **`orientation,yxz`** (identity alignment against Gyroflow Vulkan optical-flow reference: Pitch `r=+0.905`, Yaw `r=+0.962`, Roll `r=+0.933`).
  - Discovered A7R3's **3.05× Roll sensor gain difference** (`Pitch/Yaw = 0.001200 rad/s/cnt`, `Roll = 0.000394 rad/s/cnt`) and normalized all 3 axes into a single standard Gyroflow `gscale = 0.000100 rad/s/cnt`.
  - Discovered hidden **5.12× high-gain fine Pitch/Yaw gyro channels** (`BNB3 +0x0C/+0x0E`, `r=0.9804` with `BNB3 +0x2A/+0x2C`).
- **Standalone Pure-RAM Auto `.GCSV` Logger (`a7r3_gyro_rec.c`, v1.1)**:
  - **Zero code / GOT / vtable hooks** (coexists cleanly with [a7r3-ram-extension-menu](https://github.com/Kevin2651486613/a7r3-ram-extension-menu)).
  - **0.50 s pre-roll + 0.50 s post-roll** + dynamic Q8 stillness zero-bias tracking + exact 60.000000 Hz Bresenham timestamps (zero floating-point / zero `libgcc` helpers).
  - Automatically detects every video recording start/stop and writes matching **`\GYRO\Cxxxx.GCSV`** on the exFAT/FAT32 SD card without touching `PRIVATE\M4ROOT\CLIP`.
  - Real-camera verified across consecutive 4K recordings (`C0009`–`C0011.MP4`), auto-syncing in Gyroflow v1.7.1 in **4.98 s** with **5.3 ms** drift across the clip.

---

## Verified A7R3 FW 3.10 Sensor Map

| Channel / Sensor | `av-cam.bin` VA | `/dev/mem` PA | Format & Verified Calibration |
| :--- | :--- | :--- | :--- |
| **Bonobo 16-slot 60 Hz Gyro Ring** | `0x6460C780` | `0x0460C780` | `u16 LE widx (0..15)`; `+8 + slot*20`: `s16 LE gx, gy, gz`, `u16 LE exe` (`0`=USB, `32`=LiveView/Rec) |
| **Pitch Gyro (Coarse)** | `0x640C371A` | `0x040C371A` (`BNB3+0x2A`) | `BE s16`, `0.001200 rad/s/cnt` (`0.06875 °/s/cnt`, `±130 °/s`) |
| **Yaw Gyro (Coarse)** | `0x640C371C` | `0x040C371C` (`BNB3+0x2C`) | `BE s16`, `0.001200 rad/s/cnt` (`0.06875 °/s/cnt`, `±130 °/s`) |
| **Roll Gyro (Dedicated)** | `0x640C374C` | `0x040C374C` (`BNB3+0x5C`) | `BE s16`, `0.000394 rad/s/cnt` (`0.02257 °/s/cnt`, `±50 °/s`, 3.05× gain) |
| **Pitch/Yaw Fine Gyro (5.12×)** | `0x640C36FC/FE` | `0x040C36FC/FE` (`BNB3+0x0C/0E`) | `BE s16`, `r=0.9804` linear with coarse Pitch/Yaw |
| **3-Axis Accelerometer** | `0x640C364A..4F` | `0x040C364A` (`BNB1+0x5A/5C/5E`) | `BE s16`, `1g ≈ 16384` (`ascale = 0.00006104`) |
| **IBIS Hall Position** | `0x640C3708/0A` | `0x040C3708` (`BNB3+0x18/1A`) | `BE u16` centered at `0x8000` (`agus_pos(P/Y)`) |
| **`ACTSENS_R_I` (6-axis SPI IMU)** | `0x6439A404` | `0x0439A404` | **Disabled on A7R3** (`+0xC6 GUARD == 0`) |

Full technical notes & disassembly trace: [docs/BONOBO_GYRO_RE.md](docs/BONOBO_GYRO_RE.md).

---

## Repository Structure

```text
a7r3-gyroflow-research/
├── docs/
│   └── BONOBO_GYRO_RE.md              # Full reverse engineering & calibration report
├── src/
│   ├── gyro_probe/
│   │   ├── gyro_hz_bench.c            # 1 kHz read-only /dev/mem rate benchmark
│   │   └── gyro_mem_probe.c           # Auto-triggered 60 Hz 3-axis calibration capture probe
│   └── gyro_rec/
│       └── a7r3_gyro_rec.c            # Standalone pure-RAM auto .GCSV sidecar logger v1.1
└── tools/
    ├── analyze_ibis_gyro.py           # Static av-cam.bin xref finder (Capstone)
    ├── probe_gyro_live.py             # Build / arm / fetch live /dev/mem probe
    ├── deploy_gyro_rec.py             # Build / pure-RAM inject / status / stop standalone logger
    ├── read_sd_exfat_ro.py            # Strictly read-only exFAT reader over USB Service Terminal
    └── verify_gyro_optical_flow.py    # Pure ffmpeg + numpy 2D FFT optical-flow calibration verifier
```

---

## Quickstart (Standalone Pure-RAM Logger)

Prerequisites:
- Clone [a7r3-ram-extension-menu](https://github.com/Kevin2651486613/a7r3-ram-extension-menu) and set `A7R3_EXT_MENU_DIR=/path/to/a7r3-ram-extension-menu`.
- Extract your own A7R3 FW 3.10 `/lib` (`libc-2.11.2.so`, `libdl-2.11.2.so`, `libpthread-2.11.2.so`) and set `A7R3_FW_LIB_DIR=/path/to/fw_libs`.
- ARMv7-A `clang` + `ld.lld` (Linux or Windows WSL2).

```bash
# 1. Build standalone ARMv7-A pure-RAM logger (.so)
python tools/deploy_gyro_rec.py --build

# 2. Inject into running im.elf over USB Service Mode (zero Flash writes)
python tools/deploy_gyro_rec.py --inject

# 3. Unplug USB, turn OFF in-camera SteadyShot (IBIS) for best Gyroflow results,
#    and record video normally. Each clip auto-saves \GYRO\Cxxxx.GCSV on your SD card!

# 4. Check runtime log or cleanly unload
python tools/deploy_gyro_rec.py --status
python tools/deploy_gyro_rec.py --stop
```

### Gyroflow Import Tips
- Pair `PRIVATE/M4ROOT/CLIP/Cxxxx.MP4` with `GYRO/Cxxxx.GCSV`.
- Set A7R3 4K full-frame rolling shutter (`frame_readout_time`) to **`24.5 ms`** (Super35 ~`15 ms`).
- Turn **OFF** in-camera IBIS (SteadyShot) when shooting for Gyroflow to eliminate optical-vs-sensor counter-motion.

---

## License

GPL-3.0 — see [LICENSE](LICENSE) and [CREDITS.md](CREDITS.md).
