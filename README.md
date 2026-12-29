# MLK-L1-7020 (Zynq-7020) + AD9361 SDR 仓库

基于米联客 `MLK-L1-CZ06-7020`（`xc7z020clg484-1`）与 `AD-FMCOMMS3-EBZ`（AD9361）的软件无线电工程仓库，包含板级bring-up、Linux/IIO 设备树与工具、GNU Radio 仿真/联调脚本，以及 **SDR 特雷门琴 / CW 多普勒雷达**项目。

## 目录结构

| 目录 | 内容 |
|---|---|
| `docs/architecture/` | 总体架构设计、ADI 迁移计划、Vivado 集成笔记、GNU Radio/Linux IIO/WiFi 感知方案、TX 合规准则 |
| `docs/board/` | Zynq 板卡资源、基础使用、PS7 对照、实例调研、板级测试基准 |
| `docs/reports/` | L4–L6、STEP1–STEP7 里程碑验收报告、TX 会话记录单及关键结果图（`figs/`） |
| `docs/learning/` | Zynq + AD9361 SDR 学习路线分册（01–08） |
| `bringup/jtag/` | Vivado/XSCT/JTAG 启动脚本、PS7 初始化脚本（`ps7_init_mlk.tcl`）、串口抓包脚本 |
| `bringup/dts/` | ADI 2021_R2 FMCOMMS2/3 参考设备树 |
| `bringup/utils/` | FFT 分析、串口控制、IIO 探测与启动辅助脚本 |
| `gnuradio/sims/` | 纯主机 GNU Radio 仿真与离线解调脚本（AM/FM/频偏） |
| `gnuradio/board/` | 板级联调脚本（433 扫频、单音、AM/FM、频偏、WiFi 采集、速率漂移） |
| `projects/theremin/` | **SDR 特雷门琴 / CW 多普勒雷达**主程序（支持单通道 TX1→RX1 相干模式，无需 RX2） |

## 常用入口

### SDR 特雷门琴（单通道直连模式，无需 RX2）

在 WSL Ubuntu 中使用系统 Python（包含 GNU Radio 3.10.9）：

```bash
cd projects/theremin
/usr/bin/python3 theremin.py status
/usr/bin/python3 theremin.py survey --freq 433.65e6
/usr/bin/python3 theremin.py play --freq 433.60e6 --ant-sep 2.5 --txgain -40 --rxgain 40
```

## 当前进展

- **板级 bring-up 与验证**：完成 Zynq-7020 + AD9361 启动链路、Linux/IIO 通信、433 MHz / 2.4 GHz 只收不发环境扫描及 WiFi OFDM 信道接收验证（见 `docs/reports/`）。
- **SDR 特雷门琴（单通道 `433.60 MHz` 近场模式，无需 RX2）**：
  - 已完成多轮人手实测迭代（修复 cyclic TX DMA 掉线、杂波图吞手、热漂移锁死、过渡区相位旋转丢信号等核心问题）；
  - 双 433 MHz 胶棒天线张开至 **~70° V 字形**、合规 `txgain=-40 dB` 下，已验证空房间 `0%` 误报、近→远快速拉离干净掉锁、稳定工作区约 `1–20 cm`；
  - `test_tracker.py` 10/10 场景通过，详见 `projects/theremin/ENV_AND_CODE_REVIEW.md` 第 7 节。

详细操作与测试环境分析见：
- `projects/theremin/特雷门琴_现场操作指导.md`
- `projects/theremin/ENV_AND_CODE_REVIEW.md`

## 安全与合规

- 所有 TX 实验须遵守 `docs/architecture/TX发射_频段合规与干扰防控准则.md`。
- 默认收尾务必执行 `python projects/theremin/board_ctl.py txoff` 将 DDS 归零并把 TX 衰减置为 `-89.75 dB`。
