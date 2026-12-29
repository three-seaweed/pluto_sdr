# L5 遗留项排查报告 —— TX 数据通路（T0/T1）

日期：2026-11-22 09:23–09:50　负责：l5-tx-investigation 子代理
范围：L5 遗留"TX DMA 单音失败（RX 收宽带噪声）"+ 09:20 UART 报 cf-ad9361 时钟 1105926513 Hz 观察项。

## 结论（TL;DR）

**TX 数据通路本身是好的。** 在 FCLK0=100 MHz（ps7_init 原生 `0x00200500`，无任何手工补丁）下，DAC_DMA_EXAMPLE 单音经 SMA 环回在 RX 端是**干净单音 481 kHz**（period-16 相关 0.978，最强杂散 −32.7 dBc），09:33:57 复跑全流程 PASS（122880554 Hz + `L5DUMP_END` + `Done.`）。

历史 L5"宽带噪声 FAIL"和 09:20 的 1105926513 Hz 异常，**根因都是 FCLK0 分频被改坏**：

1. **09:20 异常根因**：`no-OS/.../psinit/ps7_init.tcl` 在 **09:19:26 被手工改成 `0x01200500`**（原 0x00200500 + 0x01000000）。Zynq FPGA0_CLK_CTRL 的 **DIVISOR1 字段在 bits[26:20]**（实证：0x00100500→FCLK1=200M、0x00200500→100M、0x00400500→50M），所以 0x01200500 ⇒ DIVISOR1=18 ⇒ **FCLK0 = 1000MHz/5/18 = 11.11 MHz（=100/9）**。axi_ad9361 的时钟测量寄存器（`axi_adc_init_finish` 读 REG_CLK_FREQ×REG_CLK_RATIO，驱动按 up_clk=100 MHz 折算，见 axi_adc_core.c:616-634）随 AXI 参考时钟慢 9× 报 9×：1105926513 ≈ 122880554×9.0000。AXI/HP 全链路慢 9× ⇒ HP 读带宽 44MB/s 远低于 30.72MSPS×4ch×2B=245MB/s ⇒ DMA FIFO underflow ⇒ 整个 dump（含 RX）变宽带噪声。
2. **坑 7 的"bit24=FCLK0 使能位"是误诊**：bit24 属于 DIVISOR1 字段，`|= 0x01000000` 实际把 DIVISOR1 从 2 改成 18（100M→11.1M），不是"使能"。FCLK0 的时钟门控由 **APER_CLK_CTRL(0xF8000124)=0x0C200003** 完成（ps7_init 每次都会写，本次实测回读确认），这解释了"无补丁流程"AXI 为什么一直能通。
3. **历史 run_l5.tcl 补丁 `0x03000500` ⇒ DIVISOR1=3 ⇒ FCLK0=66.7 MHz**，同样欠带宽 ⇒ 当时的三次"BIST 分层隔离"中 TX DMA 单音 FAIL 判定（宽带噪声）全部产生于坏时钟下，**"TX LVDS 时序未收敛"的推断不成立**（坑 10 的 TX 数字调谐失败是另一独立问题，其跳过模式不受影响）。
4. **预期单音频率修正**：`sine_lut_iq[1024]`（axi_dac_core.c:128）实为 **128 词/周期、共 8 个周期**（I 峰值 0x2666 在 idx32，Q 峰值在 idx0，I/Q 同词打包 I<<16|Q）⇒ 期望单音 = fs/64 = **480 kHz**（4056 点窗 FFT 峰 484.7 kHz、时域相位估计 481.3 kHz，误差 <0.3%）。L5 报告原判据 "fs/1024 = 30 kHz" 对该 LUT 是错的。

## 实验与证据

### T0 采样率核实（FFT，test_ws/l5_fft_all.py / l5_fft_last.py）

对 `L5_uart.log` 中 4 次 dump 分别做 Blackman 窗复数 FFT（4050–4056 对）：

| dump | 对应运行 | 判据时钟 | I/Q rms | 峰/估计频率 | period-16 相关 | 最强杂散 | 判读 |
|---|---|---|---|---|---|---|---|
| 1 | 11-21 23:16 run_final（0x00200500） | 122880554 | 199/198 | 485.2/481.5 kHz | 0.977 | −30.8 dBc | 干净单音 |
| 2 | 11-22 08:48 run_final（0x00200500） | 122882080 | 216/215 | 485.5 kHz | 0.966 | −28.4 dBc | 干净单音 |
| 3 | **11-22 09:20（0x01200500 坏时钟）** | **1105926513** | 193/194 | 485.2（时域 415，失真） | 0.727 | **−0.5 dB** | 宽带噪声 |
| 4 | **11-22 09:33 本次复跑（0x00200500 修复）** | **122880554** | 194/193 | 484.7/**481.3 kHz** | **0.978** | **−32.7 dBc** | **干净单音 PASS** |

- 实测频率既不等于 30 kHz 也不等于 270 kHz（9×30k）⇒ 排除"数据 9× 速率"假设，支持"FCLK0 慢 9×"。
- 1105926513/122880554 = 8.99999 ⇒ 100MHz/9 = 11.11 MHz。
- `sine_lut_iq` 前 4 词 `0x00002666, 0x01E2265A, 0x03C32636, 0x05A225FB`：I 从 0 升，Q=0x2666 递减 ⇒ Q 峰在 idx0、I 峰在 idx32 ⇒ 周期 128 词 ⇒ fs/64=480 kHz。

### 修复动作

`no-OS/projects/ad9361/build/app/_ide/psinit/ps7_init.tcl` 三处 `0x01200500` → **`0x00200500`**（与 BD 生成版 `hdl/.../fmcomms2_mlk7020.gen/.../ps7_init.tcl`、zc702 版、v22 板厂版全部一致）。

### 复跑验证（2026-11-22 09:33，黄金流程 run_final.tcl，无任何 SLCR 补丁）

```
09:33:57.927 cf-ad9361-lpc: Successfully initialized (122880554 Hz)
09:33:58.305 ad9361_init : AD936x Rev 2 successfully initialized
09:33:58.430 cf-ad9361-dds-core-lpc: Successfully initialized (122880554 Hz)
09:33:58.493 DAC_DMA_EXAMPLE: address=0x134090 samples=65536 channels=4 bits=16
L5DUMP_BEGIN → 4056 对 → L5DUMP_END → Done.
```
run_final_result.log：`bit loaded / ps7_init OK / post_config OK / DDR OK / elf verify OK (try 1)`。全部基准判据满足。

### T1 寄存器证据（con 完成后 DAP 直读，test_ws/l5_regdump.tcl → l5_regdump.log）

| 寄存器 | 值 | 解读 |
|---|---|---|
| 0xF8000170 FCLK0_CTRL | 0x00200500 | div0=5, div1=2 ⇒ 100 MHz ✓ |
| 0xF8000124 APER_CLK_CTRL | 0x0C200003 | FCLK0 门控开（ps7_init 职责，无需补丁）|
| 0xF8000100 IO_PLL | 0x00028008 | DIV=40（25M×40=1000MHz），已锁定 |
| 0x79020000 RX core ID | 0x000A0262 | AXI 活、IP 版本正常 |
| 0x79024000 TX core ID | 0x00090162 | up_dac_common VERSION ✓ |
| TX DMAC 0x7C420418 | 0x003FFFFF | 4MB TX 传输配置痕迹 ✓ |
| RX DMAC 0x7C400428/0x84 | 0x1 / 0x3 | RX 传输完成、IRQ pending ✓ |

注意：我按 up_dac_common 块（COMMON_ID=0x10 ⇒ up_raddr[13:7]=0x10 ⇒ +0x2000 区）猜的 TX_DAC 子寄存器地址（0x79026040/54/5C/88）全部回读 0xDEADDEAD（未映射），地址推导与该 BD 实际译码不符，后续如需逐位查 UNF 计数请以 BD 实际 interconnect 地址为准（不影响本结论）。

## 对既有文档的修正建议（建议 lead 采纳）

1. 坑 7 表述改为：FCLK0 使能由 APER_CLK_CTRL(0xF8000124) 完成，0xF8000170 无需手工改；任何对 0xF8000170 的 `|=` 补丁都会破坏 DIVISOR1（bits[26:20]，非 bit24 使能位）。
2. L5 判据（L5_环回单音FFT报告.md 头表 & 基准 §2）更正：TX 单音期望 **~480 kHz（fs/64）**，杂散 ≥30 dBc 即 PASS；30 kHz 判据源于对 sine_lut_iq 周期的误读。
3. 11-20 L5 报告的"TX 数据通路 FAIL（噪声）"结论应改判：噪声是坏 FCLK0 的 underflow 产物；TX 数字通路实际可用（坑 10 TX 调谐失败仍是独立遗留项）。
4. 基准 §0.5"严禁手工补 FCLK0"继续有效，且新增理由：补丁会改坏分频，且 APER_CLK_CTRL 已覆盖使能需求。

## 遗留项

1. 坑 10：TX 数字接口调谐 32 组全 FAIL（skip_mode=1 跳过）——独立问题，本次数据表明 TX 数据在跳过调谐下仍然正确，优先级可下调。
2. TX_DAC UNF 状态寄存器地址待按 BD 实际译码确认（本次探测未命中）。
3. RX 捕获与 TX 发送用同一 4MB 非周期窗口（10 ms 延迟 + 533 µs 捕获），如需长期观测可改回 DDS 模式（`axi_dac_set_datasel(DDS)`）做免 DMA 的持续单音。
4. 板卡**无需断电**：全程 JTAG 正常，本次未出现 APB/port closed 异常。

环境：无补丁黄金流程（run_final.tcl）+ COM9 监听（PID 8064 的既有捕获，写入 L5_uart.log）；分析脚本 `test_ws/l5_fft_all.py`、`test_ws/l5_fft_last.py`；寄存器脚本 `test_ws/l5_regdump.tcl`、`test_ws/l5_regdump.log`。
