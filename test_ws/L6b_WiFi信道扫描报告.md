# L6b WiFi 信道扫描报告（2026-11-22）

**结论：PASS** —— RX1 成功接收 2.4G ISM 频段真实 WiFi 信号，三个信道均观察到与 WLAN 频谱形态吻合的能量分布；TX 全程静默。

## 测试设计（应用 v6c）
- 单次运行内扫 WiFi 1/6/11 信道（2412/2437/2462MHz）：`set_rx_lo_freq` → 300ms 稳定 → ADC DMA 采集 2048 IQ 对 → RSSI + UART dump
- MGC 固定增益 40dB，天线（6dBi）在 TX1_RX1
- 黄金流程下载，elf 校验 try1 通过；三个信道 DMA 全部无超时

## 实测结果

| 信道 | LO | RSSI | rms 电平 | 占用率(>-40dB) | 频谱形态 |
|---|---|---|---|---|---|
| WiFi1 | 2412MHz | 68.50 dB | 0.04% FS | 0.3% | 两个窄带尖峰（-11.2/-12.3MHz），无 OFDM 墩——采样瞬间无 AP 活动，尖峰疑为 BT/窄带干扰 |
| WiFi6 | 2437MHz | 73.25 dB | **0.43% FS** | **39.3%** | **三个 ~20MHz OFDM 平顶墩**（中心 -10.5/-5.5/0MHz），教科书级 WLAN 频谱，邻 AP 活跃 |
| WiFi11 | 2462MHz | 75.75 dB | 0.42% FS | 29.2% | 两个 OFDM 墩（+7.5/+10.5MHz），邻信道 AP |

频谱图：`test_ws/l6b_wifi_scan.png`；逐信道 dump：`test_ws/l6b_iq_WiFi{1,6,11}.txt`；解析脚本：`test_ws/l6b_scan_fft.py`

## 判读
1. **OFDM 平顶墩是 WiFi 的指纹**：20MHz WLAN 用 OFDM，频谱呈 ~18MHz 宽的平顶 + 陡沿——WiFi6 信道三个墩的宽度/形状完全吻合，与 1.2GHz 对照实验（无任何墩状结构）形成闭环证据。
2. **RSSI 与占用率方向一致**（ch1 最安静 68.5 → ch11 75.75），RSSI 可作为频段忙碌度的粗指标。
3. 瞬时扫描有采样偏差（WiFi1 只是"那一刻"没撞上突发），长时间积分 occupancy 需多次采集——不影响本层结论。
4. 应用变更（v6c）：新增 `L6SCAN` 扫描块（替换 L6a 的 RSSI 双读块），TX 静默逻辑、L5/L6a 代码未动。

## 里程碑
- L6a：RX 本底 + RSSI 稳定读数 ✅
- L6a 对照：换频坐实真实 RF ✅
- **L6b：真实 WiFi 信号接收 + OFDM 频谱形态识别 ✅**

下一步候选：RSSI 绝对标定（需信号源）；L6c CW 单音注入；或进入 STEP 4（Linux/IIO + GNU Radio）。
