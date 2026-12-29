# STEP 4 / G1 — Linux IIO 基线验收报告（2026-11-26）

**结论：G1 PASS** —— PetaLinux(ADI 2021_R2 内核) JTAG 引导上板，ad9361-phy + cf-ad9361-lpc + cf-ad9361-dds-core-lpc 三 IIO 设备齐全；RX-only 扫描 2.4G 三信道，ch11 出现 **30dB 信噪比的 20MHz OFDM 平顶墩**（2470MHz 附近 AP），ch6/ch1 各有 AP 能量墩——寝室真实 WiFi 信号接收成功。**全程未发射任何信号**（TX 三重静默并逐项读回验证）。

## 1. 引导链（S7）

| 环节 | 结果 |
|---|---|
| JTAG：fpga(system_top.bit) → ps7_init → ps7_post_config → DDR 自检 | 全 OK（黄金流程同构脚本 run_step4_boot.tcl） |
| 下载 u-boot + image.ub(FIT 41.9MB @0x10000000) | OK（FIT magic d00dfeed 小端读出 0xEDFE0DD0） |
| `bootm 0x10000000` → Linux | OK，**INITRAMFS rootfs**（主机名 mlk_sdr；SD 卡 p2 被自动挂到 /media/sd-mmcblk0p2，非 rootfs） |
| 内核 | 5.10.0-xilinx-v2021.2（ADI 2021_R2 树） |

### 关键排障：u-boot 静音 hang（S7 首跑零串口输出）
- 现象：下载全成功、`con` 后串口零字节。
- JTAG 读 PC = 0x040950FC → 反汇编 u-boot.elf 落在 **`hang()` 死循环**（puts "### ERROR ### Please RESET the board"）；r5/r6 指向 `init_sequence_f[1]/[2]` = **`fdtdec_setup`** 失败。
- 根因：OF_SEPARATE 构建产生两个产物，`u-boot.elf` **不含 DTB**，`u-boot-dtb.elf` 才含（解析确认内嵌 25KB FDT，含 zynq/ad9361/uart/spi/gemm 节点）。fdtdec_setup 找不到设备树 → initcall 失败 → hang，且此时 console 未初始化 → 完全静音。
- **修复：JTAG 下载 u-boot-dtb.elf（1 行改动），一次通过。**
- 次要教训：xsct 会话异常退出后 hw_server 残留会与下一实例抢 JTAG-SMT2 导致链枚举闪烁（"available targets: none"）——每次 xsct 前 `taskkill /F /IM hw_server.exe`。

## 2. IIO 三设备（S8 判据①）

```
iio:device0 ad9361-phy               （RX_LO/TX_LO altvoltage0/1、增益、RSSI、ensm=fdd）
iio:device2 cf-ad9361-dds-core-lpc   （TX DMA + 8 音调发生器）
iio:device3 cf-ad9361-lpc            （RX DMA，4ch le:S12/16>>0，buffer capable）
```
probe 日志：`ad9361_probe: AD936x Rev 0 successfully initialized`；`cf_axi_adc ... probed ADC AD9361 as MASTER`；`axi_sysid [fmcomms2] on [mlk7020] git hdl_2021_r2`。

## 3. TX 静默（用户铁律）——三重保险，全部读回验证

| 措施 | 设置 | 读回 |
|---|---|---|
| DDS 音调 | 8×`altvoltage{0..7} raw=0`（cf-ad9361-dds-core-lpc） | raw=0 ✓ |
| TX 增益 | `out voltage0/1 hardwaregain = -89.75dB`（最大衰减） | -89.75 ✓ |
| TX 本振 | `altvoltage1 powerdown=1` | 1 ✓ |
| 采样旁证 | RX DMA 里 TX monitor lane（lane2/3/6/7）rms 仅 8.5c 数字空闲态 | ✓ |

## 4. WiFi 扫描（S8 判据②-④）

配置：MGC **60dB**（两 RX 通道）、RX LO 2412/2437/2462MHz、30.72MSPS、18MHz BB 带宽、每次换频 1s 稳定。
采集：`iio_readdev -T 10000 -b 1024 -s 32768 cf-ad9361-lpc`（256KB/信道，16384 复样本）。
回传：板上无 base64 → `gzip | od -v -An -tx2` 串口编码（字内字节序 PC 侧还原），逐信道 262144B 完整回传。

| 信道 | RSSI(驱动未标定) | 频谱形态（Welch 8×2048） |
|---|---|---|
| ch1 2412M | 104.00 dB | -14.5M 墩（2397M）、+8..+9.5M 墩（2420M）、+13.5M 墩 |
| ch6 2437M | 87.75 dB | +8..+10M 平顶墩（2445M）、±15M 边缘有邻信道能量爬坡 |
| ch11 2462M | 85.25 dB | **+8..+12M 教科书级 20MHz OFDM 平顶墩（~2470M AP，高出本底 ~30dB）**、-5.5M/-4M 墩、+1M 墩 |

频谱图 `test_ws/step4_wifi_scan.png`；原始数据 `test_ws/final_rx_ch{1,6,11}.bin`；脚本 `test_ws/step4_fft.py`。

### 与 L6b 裸机基线的对照判读
- **形态学一致**：20MHz 平顶 + 陡沿的 OFDM 墩 = WLAN 指纹，与 L6b ch6/ch11 结论同构 → Linux/IIO 数据通路真实可信。
- 配置差异需注明：L6b 当日强场 MGC 40dB；本日场景弱 ~17dB（1.2G 对照：rms 只有 2.4G 的 30%），60dB 增益才把 AP 墩抬出本底。RSSI 数值两代口径不同（驱动未标定），不做绝对比较——与用户"未做 RSSI 标定"的口径一致。
- 诊断记录：40dB 时曾见"全带平坦本底"，用 1.2GHz 对照法排除环境（1.2G 同样有本底）、排除字格式（清零低 4 位/移位无变化）、排除数据链相关（三捕获互相关≈0）——定性为接收链自噪声 × 弱信号场景的相对效应。

## 5. 遗留项
- 串口 115200 传 256KB ≈ 1-2 分钟/信道——量产调试应落 SD 常驻（S7b）或打通网口（PHY 型号仍未知，`macb Could not attach PHY(-22)`，占位 phy@1 待核实）。
- u-boot `setenv bootargs ... root=/dev/ram0` 已固化进 boot 自动化（防止 u-boot 环境变量把 root 指到 SD）。
- G2（ad9361-iiostream）与 G3（GNU Radio）按原计划另起。

## 里程碑
- S0–S6 构建 ✅（5267 任务）
- S7 JTAG 引导 Linux ✅（u-boot-dtb.elf 教训留档）
- **S8 = G1 IIO 基线 ✅（三设备 + RX-only WiFi 频谱复现）**
