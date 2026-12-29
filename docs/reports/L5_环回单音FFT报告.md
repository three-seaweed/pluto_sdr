# L5 环回单音 FFT 验证报告

日期：2026-11-20 21:10–22:30　负责：L5 验证 agent　板卡：MLK fmcomms2 + Zynq7020（独占）

## 结论（TL;DR）

**L5 判定：FAIL（TX 数据通路），但已将故障精确隔离到 FPGA→AD9361 的 TX LVDS 数据时序；RX 全链路与 TX RF/环回电缆实测通过。**

| 分链路 | 验证方法 | 结果 |
|---|---|---|
| RX 数字链路（AD9361 RX→LVDS→axi_adc→DMAC→DDR→UART dump→PC 解析 FFT） | AD9361 片内 BIST tone 注入 RX（`ad9361_bist_tone(BIST_INJ_RX, …)`） | ✅ **PASS**：接收为完美周期 8 采样正弦（~fs/8），I/Q 正交关系正确，5 级量化干净无杂散 |
| TX RF 链路 + SMA 环回电缆（J112→J110）（TX DAC→RF→LO→电缆→RX RF） | BIST tone 注入 TX（`BIST_INJ_TX`），RX 正常接收 | ✅ **PASS**：RX 谱在 ~3.39 MHz 出现明确主峰（时域相位估计 3.385 MHz 与 FFT 3.388 MHz 一致），环回电缆已物理接通，TX 射频通路可用 |
| **TX 数据通路（TX DMA→dds-core(DMA 模式)→TX LVDS→AD9361 数据口）** | DAC_DMA_EXAMPLE：cyclic/长非周期发送 sine_lut_iq（理论单音 fs/1024 = 30 kHz） | ❌ **FAIL**：RX 收到宽带类噪声（最强杂散仅比峰低 0.2–0.6 dB，SNR 为负），无 30 kHz 单音 |

结论与 L3 遗留观察项（坑 10：TX 数字接口调谐 32 组延迟全失败）完全吻合：**TX 侧 LVDS 数据时序未收敛，AD9361 收到的 TX 数据是乱的**。这正是 L4（hdl，axi_ad9361 延迟整改，构建已在后台进行）要修的对象。L4 新 bit 出来后，直接重跑本报告的默认测试即可（源码已还原为标准 DMA 单音测试 + dump）。

## 测量设置

- no-OS 2021_R2 `projects/ad9361`，elf 为 2026-11-20 21:37–22:20 间多次构建（Windows 原生 make + Vitis 2021.2 工具链；本会话 WSL 被拒 `WSL_E_ACCESS_DENIED`，改用 `C:\Xilinx\Vitis\2021.2\gnuwin\bin\make.exe` + `HARDWARE=build/tmp/system_top.xsa` 增量构建，BSP 复用 L3 产物）。
- 上板流程：`test_ws/run_l5.tcl`（复用 L3 已配置的 PL/PS；FCLK0 补丁 0xF8000170=0x03000500；rst -processor → dow → con）。
- UART：COM9 / 115200 8N1（`test_ws/uart_capture_l5.ps1` → `test_ws/L5_uart.log`；实际 stdout 波特率为 BSP 默认 115200，parameters.h 的 921600 不生效于本非 IIO 构建）。
- RX 采样率 30.72 MSPS（rx_path_clock_frequencies 末级 30720000），LO 2.4 GHz FDD，BW 18 MHz。
- dump：RX1 I/Q 各 4096 样本（`%04x,%04x`，标记 L5DUMP_BEGIN/END），解析后约 4050 对完整（少量行被捕获时间戳截断丢弃，不影响定性）。
- FFT：Blackman 窗、4096 点复数 FFT、单边谱（`test_ws/l5_fft.py`，numpy）。

## 源码改动（no-OS，均带 L5 标记）

1. `src/app_config.h`：打开 `#define ADC_DMA_EXAMPLE`、`#define DAC_DMA_EXAMPLE`。
2. `src/main.c`：
   - RX 抓取后新增 RX1 I/Q dump（`L5DUMP_BEGIN/END`，`L5_DUMP_IQ_PAIRS` 可控）。
   - **TX DMAC 无硬件 cyclic**（写 FLAGS=DMA_CYCLIC 读回失败，报 "Transfer mode not supported!"）：改为填充 4 MB dac_buffer（LUT 重复 1024 次，`DAC_BUFFER_SAMPLES=1048576`，`src/parameters.h`）单次长发送（≈34 ms），TX 启动后 10 ms 内完成 533 µs 的 RX 抓取。
   - BIST 诊断调用（默认注释保留）：`ad9361_bist_tone(BIST_INJ_RX/TX, 30000, -20, 0)`。注意 BIST 音调 NCO 很粗（约 fs/32 步进），30 kHz 请求实际落在 ~3.39 MHz；注入电平 0 dB 会打满 ADC（±2048 削波），用 -20 dB。
   - `digital_interface_tune_skip_mode=1` L3 已在位（main.c 无条件赋值），未动。
3. `test_ws/`：`run_l5.tcl`、`uart_capture_l5.ps1`、`l5_fft.py`、`l5_plot.py`、产物 `L5_uart.log`、`L5_rx1_samples.csv`、`L5_fft_spectrum.png`。

## 三次关键实测数据

| 运行 | 配置 | I/Q rms | 峰频 | 最近杂散 vs 峰 | 判读 |
|---|---|---|---|---|---|
| #1 (21:40) | DMA 单音（RF 环回） | 455/456 | 849.5 kHz（宽谱） | -0.5 dB | 噪声，无单音 |
| #2 (21:56) | BIST tone→RX 注入 0 dB | 1448（削顶 ±2048） | 3.39 MHz | -10.9 dB | 能量到达但饱和 |
| #3 (22:05) | BIST tone→RX 注入 -20 dB | 181 | 3.39 MHz | — | **干净周期 8 正弦**：I 序列 255,181,0,-182,-256,-182,0,181，Q 滞后 2 样本=90°，仅 5 个电平 → RX 链路 PASS |
| #4 (22:22) | BIST tone→**TX** 注入 -20 dB（RF 环回） | 386 | **3.388 MHz**（时域估计 3.385 MHz） | -10.7 dB | 环回电缆通、TX RF 通 |

谱图（运行 #4）：`L5_fft_spectrum.png`

## 排障指引（下一步）

1. **等 L4 新 bit**（hdl/projects/fmcomms2/mlk_l1_7020，axi_ad9361 延迟/FB_CLK 相位整改）→ 重新 `make` + `run_l5.tcl`，判据即本报告头表的 TX 数据通路一行：RX FFT 应出现 ~30 kHz（fs/1024）单音且杂散 ≥30 dBc。
2. 若 L4 后仍失败：TX 数据常零/常满幅否（本次为"类噪声"，说明数据有幅度但时序错位）；用 `BIST_LOOPBACK`（`ad9361_bist_loopback(phy,1)`，走 REG_OBSERVE_CONFIG，注意 0x3F4 是 PRBS/tone 寄存器，直接写 0x3F4 无效）在片内环回 TX 数据做进一步隔离；再回头查 FB_CLK/TX_FRAME 信号质量（计划文档坑 10 的既定路线）。
3. I/Q 平衡粗查：注入直通时 I/Q rms 失配 0.00–0.49 dB，正交良好；TX2A→RX2A 可选验证待 TX 数据通路修复后一并做（改 `one_rx_one_tx_mode_use_tx_num/rx_num=2`）。

## 环境备注

- 本会话（l5-loopback 子 agent）内 WSL 完全不可用（`WSL_E_ACCESS_DENIED`，含 `wsl -l`）；改用 Windows 原生构建链可行，速度更快（增量 <30 s）。注意 make 编译的是 `build/app/ad9361/src/` 下的源副本，改 `src/` 后需同步或 `make update`。
- 期间 `.sdk/system_top.xsa` 一度被 L4 的 Vivado 构建移除，用 `build/tmp/system_top.xsa` 副本作 HARDWARE 前置即可（BSP 已生成，不会重跑 xsct）。
- 板卡已释放：UART 捕获已停止（COM9 释放），xsdb 断开，elf/board 停在最后一次运行的空转状态。
