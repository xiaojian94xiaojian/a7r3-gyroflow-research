# Sony A7R III (ILCE-7RM3, FW 3.10) Bonobo 5-Axis IBIS Gyroscope Reverse Engineering Report

**English** | [简体中文](BONOBO_GYRO_RE.zh-CN.md) | [Back to README](../README.md)

> **Scope**: Clean-room interoperability research on stock official **Sony ILCE-7RM3 FW 3.10** (`37113_08.2019110603`, CXD90045 RTOS `av-cam.bin` + ARM Linux `3.0.27_nl-rt106+`). No proprietary binaries are included.

---

## 1. Motion Sensor Path Triage on CXD90045 / A7R3

| Subsystem | Hardware Source | Status on A7R3 FW 3.10 | Notes |
| :--- | :--- | :--- | :--- |
| Linux `accel.ko` | NXP `MMA8452Q` 3-axis accel (`I2C`, `WHO_AM_I=0x2A`) | Active | Used for digital level (`libdig_level.so`); no angular rate. |
| RTOS `ACTSENS_R_I` | SPI SIO ch4 (`0xF2405800`, 2.25 MHz, ST LSM6DS-like) | **Disabled** (`PA 0x0439A404 + 0xC6 GUARD == 0`) | Verified all-zero in live `/dev/mem` reads on A7R3. |
| RTOS FC `Gyro Data >>` | `sMod GMV` global motion vector (`VA 0x63AF86E2`) | Optical flow only | Not physical gyroscope data. |
| **RTOS Bonobo 5-Axis IBIS** | **Dedicated 2-axis Pitch/Yaw + 1-axis Roll gyro ADC + 3-axis accel + Hall sensors** | **ACTIVE 24/7 @ 60.00 Hz** | **Primary Gyroflow telemetry source.** |

---

## 2. Static Disassembly Coordinates (`av-cam.bin`, Base `0x635C6000`)

Address translation from RTOS VA to Linux `/dev/mem` PA:

```text
PA = VA - 0x60000000
```

### Key RTOS Functions

- `0x6386706C / 0x63867080 / 0x63867094 / 0x638670A8 / 0x638670BC`: Return pointers to the 5 contiguous `0x80`-byte Bonobo DSP1 ↔ Host sync slots `BNB0..BNB4` (`PA 0x040C3570..0x040C37EF`).
- `0x63D03960(int16_t *p0, int16_t *p1)`: Reads big-endian 16-bit Pitch (`BNB3 + 0x2A`) and Yaw (`BNB3 + 0x2C`) gyroscope ADC samples (`agus_DDSNB_AD(P/Y)`).
- `0x63D0398A(int16_t *p2)`: Reads big-endian 16-bit Roll (`BNB3 + 0x5C`) gyroscope ADC sample.
- `0x63867F48`: Periodic Bonobo sync handler (called from `0x63869D64`) that advances the **16-slot 3-axis ring buffer at `VA 0x6460C780` (`PA 0x0460C780`)** at an exact **60.00 Hz** cadence:
  - `+0x00` (`uint16_t LE`): current write index `widx` (`0..15`).
  - `+0x08 + slot * 20`:
    - `+0x00` (`int16_t LE`): `gx` (Pitch, from `BNB3 + 0x2A`)
    - `+0x02` (`int16_t LE`): `gy` (Yaw, from `BNB3 + 0x2C`)
    - `+0x04` (`int16_t LE`): `gz` (Roll, from `BNB3 + 0x5C`)
    - `+0x06` (`uint16_t LE`): `flen_mm` (live whole-mm focal length from `0x638BFBE4`, `0` during USB sleep)
    - `+0x08 / +0x0A`: secondary residual/target fields
- `0x63867FFC / 0x6386801C / 0x63868040 / 0x63868058 / 0x63868070`: Ring-buffer getters used by downstream `GInv` (`PA 0x040E1530 / 0x040E17D8 / 0x0431CAC4`).
- `0x638BFBE4`: Live focal-length helper reading **`VA 0x646117AE` (`PA 0x046117AE`, `uint16_t LE` in `0.1 mm`)** during active shooting (with manual-lens fallback at `cam_ctx + 0x828` / `0x810`).
- `0x6384D3A8`: Populates the static NUL-terminated ASCII EXIF `LensModel` buffer at **`VA 0x64655C81` (`PA 0x04655C81`)**.
- `0x63BC62D0`: Returns the global camera context **`VA 0x645F7FF0` (`PA 0x045F7FF0`)**:
  - `+0x020` (`uint32_t`): `mov_size_req` (`4` = 4K `3840×2160`, other = `1080p`)
  - `+0x024` (`uint32_t`): `frate_req`
  - `+0x1E4` (`uint8_t`): effective APS-C / Super 35 crop active flag (`0` = Full-Frame, non-zero = Super 35)
  - `+0x820` (`uint32_t`): `steadyshot_info_movie` (`0` = IBIS OFF, non-zero = IBIS ON)

---

## 3. Live Hardware Benchmarks & Dual-Gain Discovery

### 3.1 Hardware Rate Benchmark (`gyro_hz_bench.c`)

Polling `PA 0x0460C780` over 2.0087 s confirmed **120** exact `widx` increments = **59.74–60.00 Hz** continuously (16 slots = 266 ms buffer, immune to Linux `HZ=100` 10 ms tick jitter).

### 3.2 Resting Zero-Bias & Noise Floor (149 Static Frames)

- `gx` (`BNB3+0x2A`, Pitch): mean `-25.98`, std `0.61 cnt` (`~0.04 °/s`)
- `gy` (`BNB3+0x2C`, Yaw): mean `+29.09`, std `0.56 cnt` (`~0.04 °/s`)
- `gz` (`BNB3+0x5C`, Roll): mean `+1906.92`, std `3.79 cnt` (`~0.08 °/s`)
- `BNB1 +0x5A/5C/5E` (3-axis accel): `|a| ≈ 15,650..16,384 = 1g`

### 3.3 Dual-Gain Pitch/Yaw Channels

During 3-axis calibration, `BNB3 +0x0C` and `BNB3 +0x0E` tracked `BNB3 +0x2A` and `+0x2C` with linear correlation **`r = 0.9804`** and **`r = 0.9755`** at **5.12× higher gain** (`~0.013 °/s/cnt`, full scale `±25 °/s`), while `BNB3 +0x2A/+0x2C` provide wide-range coverage (`±130 °/s`).

---

## 4. Gyroflow v1.7.1 Optical-Flow Cross-Calibration

Using a 27.53 s 4K `29.97p` recording paired with simultaneous 60 Hz `/dev/mem` capture (`1,498` samples):

1. **Gravity-angle integration fit (Pitch)**: `R = 0.9905` against `atan2(az, -ay)`.
2. **Gyroflow v1.7.1 Vulkan optical-flow reference (`--ignore-file-motion`) 3×3 verification**:
   - With `orientation,yxz`, normalized `gscale_xy = 0.001200 rad/s/cnt` (`0.06875 °/s/cnt`) and `gscale_z = 0.000394 rad/s/cnt` (`0.02257 °/s/cnt`):
     - `opt[0]` (Pitch) vs `gcsv[0]`: **`r = +0.9046`**, ratio **`+1.023`**
     - `opt[1]` (Yaw) vs `gcsv[1]`: **`r = +0.9617`**, ratio **`+0.991`**
     - `opt[2]` (Roll) vs `gcsv[2]`: **`r = +0.9330`**, ratio **`+1.000`**
3. **End-to-end pure-RAM auto-recording test (IBIS OFF, 3 consecutive clips)**:
   - Automatic sidecar creation: `C0009.MP4` → `GYRO\C0009.GCSV` (`979` samples), `C0010.MP4` → `C0010.GCSV` (`1,427` samples), `C0011.MP4` → `C0011.GCSV` (`1,083` samples).
   - Gyroflow v1.7.1 auto-sync converged in **4.98 s** (`-110.2 ms` @ 5.86 s and `-104.9 ms` @ 11.19 s — **5.3 ms** total clock drift).
