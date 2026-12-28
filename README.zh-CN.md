<div align="center">

# 索尼 A7R III Bonobo 陀螺仪逆向与 Gyroflow 工具集

**面向索尼 A7R III（`ILCE-7RM3`，官方固件 3.10）的纯内存、零 Flash 写入硬件陀螺仪逆向文档、光流标定工具链与自动 `.GCSV` 日志记录器。**

[![适用机型](https://img.shields.io/badge/适用机型-Sony%20ILCE--7RM3%20(FW%203.10)-black?style=flat-square)](docs/BONOBO_GYRO_RE.zh-CN.md)
[![运行模式](https://img.shields.io/badge/运行模式-纯内存%20%7C%20零%20Flash%20写入-2ea44f?style=flat-square)](#工作原理与数据流)
[![输出格式](https://img.shields.io/badge/输出格式-Gyroflow%20.GCSV%20v1.3-0969da?style=flat-square)](#gyroflow-导入与拍摄建议)
[![上游集成](https://img.shields.io/badge/Tab7%20拓展菜单-PR%20%2331-8957e5?style=flat-square)](https://github.com/Kevin2651486613/a7r3-ram-extension-menu/pull/31)
[![开源协议](https://img.shields.io/badge/开源协议-GPL--3.0-blue?style=flat-square)](LICENSE)

[English](README.md) | **简体中文**

</div>

---

> [!CAUTION]
> **安全提示与免责声明**
> 通过 USB 工程模式（Service Mode）或 `/dev/mem` 与相机交互存在机身异常、数据丢失或失去保修等固有风险。本仓库所有工具均严格遵循**只读映射 `/dev/mem`**（`O_RDONLY` + `PROT_READ`）、**纯内存运行（`/tmp_bt`）**，并加入挂载源校验以确保**绝不写入内部 Flash/NAND（`/dev/nflash*`）**。仅在官方 **Sony ILCE-7RM3 FW 3.10**（`37113_08.2019110603`）实机验证，使用风险请自行承担。

## 项目简介

与 A7S III、A7 IV、FX3、ZV-E1 等新一代索尼微单不同，**索尼 A7R III（`ILCE-7RM3`）** 原厂固件不会在 `.MP4` 视频中写入陀螺仪元数据，因此无法直接使用 [Gyroflow](https://gyroflow.xyz/) 进行高精度后期电子增稳。

本项目通过对 CXD90045 RTOS 固件（`av-cam.bin`）进行静态逆向分析，并结合实机只读 `/dev/mem` 实时遥测，首次定位并验证了 A7R3 **Bonobo 五轴机身防抖 DSP1** 的 **60.00 Hz 三轴物理陀螺仪**数据通路；随后使用 Gyroflow v1.7.1 Vulkan 光流基准完成了三轴方向与灵敏度标定，并实现了一套无需任何 Hook 的纯内存自动记录器，可在日常录视频时自动在 SD 卡生成配对的 `\GYRO\Cxxxx.GCSV` 文件。

如果你希望在相机原生第 7 大类拓展菜单中直接通过开关控制本功能，请查看已提交至上游的集成 PR：[a7r3-ram-extension-menu#31](https://github.com/Kevin2651486613/a7r3-ram-extension-menu/pull/31)。

## 核心特性

- **定位 A7R3 物理三轴陀螺仪与加速度计**：发现 Bonobo 五轴防抖系统实时维护的 **60.00 Hz 16 槽硬件环形缓冲区（`PA 0x0460C780`）**，同步汇聚 `BNB3 +0x2A/+0x2C/+0x5C` 三轴陀螺仪与 `BNB1 +0x5A/+0x5C/+0x5E` 三轴加速度计。
- **Gyroflow 光流三轴闭环标定**：验证精确轴向配置为 `orientation,yxz`，并首次发现 A7R3 横滚轴（Roll）存在 **3.05 倍高增益差异**（俯仰/偏航为 `0.001200 rad/s/cnt`，横滚为 `0.000394 rad/s/cnt`）；机内实时归一化输出标准 `.GCSV` v1.3（统一 `gscale = 0.000100 rad/s/cnt`）。
- **发现 5.12 倍高精俯仰/偏航副通道**：定位并实测验证了 `BNB3 +0x0C/+0x0E` 高灵敏度细调通道（与主通道线性相关系数达 `r = 0.9804`）。
- **零 Hook 纯内存自动记录器（`a7r3_gyro_rec.c`）**：
  - **不修改任何 `.text` / `.got` / 虚表**，可与 `a7r3-ram-extension-menu` 完美共存。
  - 内置 **0.50 秒预滚（Pre-roll）+ 0.50 秒尾部缓停（Post-roll）**、Q8 定点动态静止零偏追踪，以及零浮点、零 `libgcc` 依赖的 60.000000 Hz Bresenham 精确时间戳。
  - 自动检测每次录制的开始与结束，直接写入 SD 卡 **`\GYRO\Cxxxx.GCSV`**，不改动原生 `PRIVATE\M4ROOT\CLIP` 目录结构。

## 工作原理与数据流

```mermaid
flowchart LR
    DSP["Bonobo 五轴防抖 DSP1"] -->|"60.00 Hz 周期同步"| RING["16 槽环形缓冲区<br/>PA 0x0460C780"]
    DSP -->|"加速度寄存器"| ACC["BNB1 +0x5A/5C/5E<br/>PA 0x040C364A"]
    RING -->|"只读 /dev/mem"| SAMPLER["纯内存记录器<br/>a7r3_gyro_rec.so"]
    ACC -->|"只读 /dev/mem"| SAMPLER
    SAMPLER -->|"Q8 零偏扣除 + 3.05x Roll 归一化<br/>0.5s 前后缓冲"| GCSV["SD 卡<br/>/GYRO/Cxxxx.GCSV"]
    GCSV -->|"与 Cxxxx.MP4 配对"| GF["Gyroflow v1.7+"]
```

## 已验证的硬件传感器内存映射（FW 3.10）

RTOS 虚拟地址到 Linux `/dev/mem` 物理地址的换算关系为 `PA = VA - 0x60000000`。

| 通道 / 子系统 | `av-cam.bin` 虚拟地址 | `/dev/mem` 物理地址 | 数据格式与实测标定 |
| :--- | :--- | :--- | :--- |
| **Bonobo 16 槽 60 Hz 陀螺仪环** | `0x6460C780` | `0x0460C780` | `u16 LE widx (0..15)`；`+8 + slot*20`：`s16 LE gx, gy, gz`、`u16 LE exe`（`0`=USB，`32`=取景/录制） |
| **俯仰陀螺仪（Pitch 主通道）** | `0x640C371A` | `0x040C371A`（`BNB3+0x2A`） | `BE s16`，`0.001200 rad/s/cnt`（`0.06875 °/s/cnt`，量程 `±130 °/s`） |
| **偏航陀螺仪（Yaw 主通道）** | `0x640C371C` | `0x040C371C`（`BNB3+0x2C`） | `BE s16`，`0.001200 rad/s/cnt`（`0.06875 °/s/cnt`，量程 `±130 °/s`） |
| **横滚陀螺仪（Roll 独立通道）** | `0x640C374C` | `0x040C374C`（`BNB3+0x5C`） | `BE s16`，`0.000394 rad/s/cnt`（`0.02257 °/s/cnt`，量程 `±50 °/s`，3.05× 增益） |
| **俯仰/偏航高精副通道（5.12×）** | `0x640C36FC/FE` | `0x040C36FC/FE`（`BNB3+0x0C/0E`） | `BE s16`，与主通道相关性 `r = 0.9804` |
| **三轴加速度计** | `0x640C364A..4F` | `0x040C364A`（`BNB1+0x5A/5C/5E`） | `BE s16`，`1g ≈ 16384`（`ascale = 0.00006104`） |
| **防抖霍尔传感器位置** | `0x640C3708/0A` | `0x040C3708`（`BNB3+0x18/1A`） | `BE u16`，中位值 `0x8000`（`agus_pos(P/Y)`） |
| **`ACTSENS_R_I`（6 轴 SPI IMU）** | `0x6439A404` | `0x0439A404` | **A7R3 未启用**（`+0xC6 GUARD == 0`） |

## 标定与实拍验证数据

### 1. Gyroflow v1.7.1 Vulkan 光流三轴交叉校验

使用 27.53 秒 4K `29.97p` 实拍素材与 Gyroflow 内置光流参考（`--ignore-file-motion`）在 `orientation,yxz` 下进行 3×3 相关性校验：

| 轴向 | 相关系数（`r`） | 幅度比（`GCSV / 光流`） | 标定灵敏度 |
| :--- | :---: | :---: | :--- |
| **俯仰（Pitch / `gx`）** | `+0.9046` | `+1.023` | `0.001200 rad/s/cnt`（`0.06875 °/s/cnt`） |
| **偏航（Yaw / `gy`）** | `+0.9617` | `+0.991` | `0.001200 rad/s/cnt`（`0.06875 °/s/cnt`） |
| **横滚（Roll / `gz`）** | `+0.9330` | `+1.000` | `0.000394 rad/s/cnt`（`0.02257 °/s/cnt`） |

### 2. 连续 4K 实拍自动落盘与同步验证

在原厂 **ILCE-7RM3 FW 3.10**（关闭机身 IBIS 防抖）上连续拍摄 3 段 4K XAVC S 素材：

| 视频文件 | 自动生成日志 | 60 Hz 采样点数 | Gyroflow v1.7.1 自动同步结果 |
| :--- | :--- | :---: | :--- |
| `C0009.MP4` | `\GYRO\C0009.GCSV` | `979` | **4.98 秒**完成自动同步（5.86s 处 `-110.19 ms`，11.19s 处 `-104.86 ms`，全程漂移仅 **5.3 ms**） |
| `C0010.MP4` | `\GYRO\C0010.GCSV` | `1,427` | 自动配对保存成功 |
| `C0011.MP4` | `\GYRO\C0011.GCSV` | `1,083` | 自动配对保存成功 |

## 目录结构

```text
a7r3-gyroflow-research/
├── README.md                          # 英文介绍文档
├── README.zh-CN.md                    # 简体中文介绍文档
├── CREDITS.md                         # 致谢与第三方开源协议说明
├── LICENSE                            # GNU GPL v3.0 协议
├── docs/
│   ├── BONOBO_GYRO_RE.md              # 完整逆向与标定报告（英文）
│   └── BONOBO_GYRO_RE.zh-CN.md        # 完整逆向与标定报告（简体中文）
├── src/
│   ├── gyro_probe/
│   │   ├── gyro_hz_bench.c            # 1 kHz 只读 /dev/mem 刷新率基准测试
│   │   └── gyro_mem_probe.c           # 自动触发 60 Hz 三轴标定采集探针
│   └── gyro_rec/
│       └── a7r3_gyro_rec.c            # 独立纯内存自动 .GCSV 记录器（v1.1）
└── tools/
    ├── analyze_ibis_gyro.py           # av-cam.bin 静态交叉引用分析脚本（Capstone）
    ├── probe_gyro_live.py             # 实机探针编译 / 触发 / 拉取工具
    ├── deploy_gyro_rec.py             # 独立记录器编译 / 纯内存注入 / 状态查看 / 停止工具
    ├── read_sd_exfat_ro.py            # 基于 USB 工程终端的严格只读 exFAT 读取器
    └── verify_gyro_optical_flow.py    # 纯 ffmpeg + numpy 二维 FFT 光流标定验证脚本
```

## 快速开始

### 环境准备

1. 克隆 [a7r3-ram-extension-menu](https://github.com/Kevin2651486613/a7r3-ram-extension-menu)（提供独立编译所需的 `a7r3_sys` 系统调用头文件及纯内存注入工具 `deploy_ram.py`）。
2. 从自己的 **ILCE-7RM3 FW 3.10** 固件中提取 `/lib` 基础库（`libc-2.11.2.so`、`libdl-2.11.2.so`、`libpthread-2.11.2.so`）。
3. 准备 ARMv7-A 交叉编译工具链（Linux 或 Windows WSL2 下的 `clang` + `ld.lld`）以及 Python 3.9+。

设置以下两个环境变量指向本地路径：

```bash
export A7R3_EXT_MENU_DIR=/path/to/a7r3-ram-extension-menu
export A7R3_FW_LIB_DIR=/path/to/a7r3_fw310_libs
```

### 编译与纯内存注入

```bash
# 1. 交叉编译独立 ARMv7-A 纯内存记录器（.so）
python tools/deploy_gyro_rec.py --build

# 2. 相机进入 USB 工程模式连接电脑，将模块纯内存注入正在运行的 im.elf
python tools/deploy_gyro_rec.py --inject

# 3. 拔掉 USB 线，在相机菜单中关闭机身防抖（SteadyShot），随后正常录制视频；
#    每段视频停录后将自动在 SD 卡写入 /GYRO/Cxxxx.GCSV。

# 4. 查看运行日志或干净停止记录器
python tools/deploy_gyro_rec.py --status
python tools/deploy_gyro_rec.py --stop
```

## Gyroflow 导入与拍摄建议

1. 从 SD 卡拷出 `PRIVATE/M4ROOT/CLIP/Cxxxx.MP4` 与对应的 `GYRO/Cxxxx.GCSV`。
2. 在 **Gyroflow v1.7+** 中导入视频后，在 **运动数据（Motion Data）** 中加载对应的 `.GCSV` 文件。
3. 手动填写 A7R3 的**果冻效应读出时间（`frame_readout_time`）**：
   - **4K 全画幅**：`24.5 ms`
   - **4K Super 35（APS-C）**：约 `15.0 ms`
4. 点击 **自动同步（Auto Sync）** 即可在数秒内完成高精度时间对齐。
5. **拍摄建议**：使用 Gyroflow 后期增稳时，建议**关闭机身防抖（SteadyShot）**，避免传感器机械位移与物理陀螺仪角速度相互抵消导致画面边缘轻微果冻或反相抖动。

## 技术文档

- [Bonobo 五轴防抖陀螺仪逆向与标定报告（简体中文）](docs/BONOBO_GYRO_RE.zh-CN.md)
- [Bonobo 5-Axis IBIS Gyroscope Reverse Engineering Report (English)](docs/BONOBO_GYRO_RE.md)

## 致谢与开源协议

本项目基于索尼相机逆向社区与 Gyroflow 开源生态的研究成果构建，详细致谢名单与第三方协议见 [CREDITS.md](CREDITS.md)。

本项目基于 **GNU General Public License v3.0** 协议开源，详见 [LICENSE](LICENSE)。
