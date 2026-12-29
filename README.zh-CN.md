<div align="center">

# 索尼 A7R III Bonobo 陀螺仪逆向与 Gyroflow 工具集

**面向索尼 A7R III（`ILCE-7RM3`，官方固件 3.10）的纯内存、零 Flash 写入硬件陀螺仪逆向文档、光流标定工具链与自动 `.GCSV` 日志记录器。**

[![适用机型](https://img.shields.io/badge/适用机型-Sony%20ILCE--7RM3%20(FW%203.10)-black?style=flat-square)](docs/BONOBO_GYRO_RE.zh-CN.md)
[![运行模式](https://img.shields.io/badge/运行模式-纯内存%20%7C%20零%20Flash%20写入-2ea44f?style=flat-square)](#工作原理与数据流)
[![输出格式](https://img.shields.io/badge/输出格式-Gyroflow%20.AGYR%20v2%20%7C%20.GCSV%20v1.3-0969da?style=flat-square)](#gyroflow-导入与拍摄建议)
[![上游集成](https://img.shields.io/badge/Tab7%20拓展菜单-PR%20%2331%20%7C%20%2332-8957e5?style=flat-square)](https://github.com/Kevin2651486613/a7r3-ram-extension-menu/pull/32)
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
- **零 Hook 纯内存自动记录器（`a7r3_gyro_rec.c`，v2.0）**：
  - **不修改任何 `.text` / `.got` / 虚表**，可与 `a7r3-ram-extension-menu` 完美共存。
  - 采用缓存一致的只读 **`pread64("/dev/mem")`** 采样（彻底消除 Linux 3.0.27 非缓存映射分叉），内置 **0.50 秒预滚 + 0.50 秒缓停**、Q8 定点动态静止零偏追踪，以及零浮点、零 `libgcc` 依赖的 60.000000 Hz Bresenham 精确时间戳。
  - 停录时同步写入无损二进制 **`\GYRO\Cxxxx.AGYR`**（`128 B` 文件头 + `N × 40 B` 样本：逐帧单调时间戳、实时 0.1 mm 动态变焦焦距、IBIS 霍尔 P/Y 位移、细通道原值、Roll 饱和与丢槽标记），并保持 **`\GYRO\Cxxxx.GCSV`** 与 **`\GYRO\Cxxxx.gyroflow`** 向后兼容，不改动 `PRIVATE\M4ROOT\CLIP`。
- **PC 端离线精算管线（`agyr_parser.py` 与 `batch_gyroflow.py`，v2.0）**：
  - 自动重建完整 Gyroflow v4 动态变焦 `file_metadata.lens_params` 与 `lens_positions` 关键帧（实测变焦编码器滞后 `0.0 ms`，Gyroflow v1.7.1 往返保留 444/444 节点）。
  - 通过物理霍尔行程（`span > 120`）自动识别防抖开启状态，并支持霍尔速度残差补偿（75 mm 防抖开启实拍光流残差 RMS 降低约 27%）。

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
| **Bonobo 16 槽 60 Hz 陀螺仪环** | `0x6460C780` | `0x0460C780` | `u16 LE widx (0..15)`；`+8 + slot*20`：`s16 LE gx, gy, gz`、`u16 LE flen_mm`（USB 休眠为 `0`） |
| **实时电子镜头焦距（0.1 mm）** | `0x646117AE` | `0x046117AE` | `u16 LE`，单位 `0.1 mm`（如 `750` = `75.0 mm`） |
| **实时 EXIF 镜头型号** | `0x64655C81` | `0x04655C81` | `\0` 结尾 ASCII 字符串（如 `"E 28-75mm F2.8-2.8"`） |
| **相机状态上下文（`cam_ctx`）** | `0x645F7FF0` | `0x045F7FF0` | `+0x20` `mov_size`（`4`=4K）、`+0x1E4` `eff_apsc`（`0`=FF/`1`=S35）、`+0x820` 视频防抖状态 |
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
| `C0012.MP4`（v1.2 @ 75mm） | `\GYRO\C0012.GCSV` + `.gyroflow` | `520` | 自动读出 `75.0 mm`（`fx = 8022.28`）、`24.5 ms` 果冻时间；零手填同步 `-93.03 ms` |
| `C0015.MP4`（v2.0 28→75→28mm 变焦） | `\GYRO\C0015.AGYR` + `.GCSV` + `.gyroflow` | `1,200` | 变焦滞后 `0.0 ms`；Gyroflow v1.7.1 往返保留 **444/444** 动态焦距节点，3 点离散度收窄至 **3.32 ms** |
| `C0016.MP4`（v2.0 75mm 防抖开） | `\GYRO\C0016.AGYR` + `.GCSV` + `.gyroflow` | `809` | 霍尔行程 `±2100`；霍尔速度补偿后光流残差 RMS 降低 **26.8% / 27.1%** |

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
│   │   ├── gyro_mem_probe.c           # 自动触发 60 Hz 三轴标定采集探针
│   │   └── gyro_phase0_probe.c        # pread64 阶段 0 标定探针（变焦扫频 / 速率 / 细通道）
│   └── gyro_rec/
│       ├── a7r3_agyr_fmt.h            # 128 B 文件头 + 40 B 样本 .AGYR v2 无损二进制协议定义
│       └── a7r3_gyro_rec.c            # 独立纯内存自动 .AGYR + .GCSV + .gyroflow 记录器（v2.0）
├── tests/
│   └── test_agyr_parser.py            # 离线单元测试（往返读写、任意截断恢复、Gyroflow v4 导出）
└── tools/
    ├── agyr_parser.py                 # .AGYR v2 解析、丢槽/饱和修复与 Gyroflow v4 动态变焦导出
    ├── analyze_ibis_gyro.py           # av-cam.bin 静态交叉引用分析脚本（Capstone）
    ├── calibrate_v2_params.py         # 光流变焦滞后与 IBIS 霍尔补偿系数拟合脚本
    ├── probe_gyro_live.py             # 实机探针编译 / 触发 / 拉取工具
    ├── run_phase0_cal.py              # 阶段 0 实机标定实验执行脚本
    ├── deploy_gyro_rec.py             # 独立记录器编译 / 纯内存注入 / 状态查看 / 停止工具
    ├── read_sd_exfat_ro.py            # 基于 USB 工程终端的严格只读 exFAT 读取器
    ├── batch_gyroflow.py              # SD 卡一键配对、.AGYR v2 注入与 Gyroflow CLI 批量同步脚本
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

### 一键批量零手填同步（v1.2 推荐）

```bash
# 查看 SD 卡上所有自动配对的素材及机内记录的镜头/焦距元数据
python tools/batch_gyroflow.py F:\

# 结合机内自动生成的 Cxxxx.gyroflow 预设批量自动同步（免手填果冻时间与内参）
python tools/batch_gyroflow.py F:\ --sync --out D:\a7r3_synced --gyroflow /path/to/Gyroflow
```

### 手动 GUI 导入

1. 从 SD 卡拷出 `PRIVATE/M4ROOT/CLIP/Cxxxx.MP4`、`GYRO/Cxxxx.GCSV` 与 `GYRO/Cxxxx.gyroflow`。
2. 在 **Gyroflow v1.7+** 中导入视频后加载 `.GCSV`，再把同名的 `.gyroflow` 预设拖入窗口，即可自动填入精确果冻读出时间（4K 全画幅 `24.5 ms` / 4K Super 35 `16.0 ms` / 1080p 全画幅 `13.6 ms` / 1080p Super 35 `6.1 ms`）与对应焦距的解析内参矩阵。
3. 点击 **自动同步（Auto Sync）** 即可在数秒内完成高精度时间对齐。
4. **拍摄建议**：使用 Gyroflow 后期增稳时，建议**关闭机身防抖（SteadyShot）**，避免传感器机械位移与物理陀螺仪角速度相互抵消导致画面边缘轻微果冻或反相抖动。

## 技术文档

- [Bonobo 五轴防抖陀螺仪逆向与标定报告（简体中文）](docs/BONOBO_GYRO_RE.zh-CN.md)
- [Bonobo 5-Axis IBIS Gyroscope Reverse Engineering Report (English)](docs/BONOBO_GYRO_RE.md)

## 致谢与开源协议

本项目基于索尼相机逆向社区与 Gyroflow 开源生态的研究成果构建，详细致谢名单与第三方协议见 [CREDITS.md](CREDITS.md)。

本项目基于 **GNU General Public License v3.0** 协议开源，详见 [LICENSE](LICENSE)。
