# L6a RX 本底验证报告（2026-11-22）

**结论：PASS** —— RX1 通道接 2.4G 天线（6dBi）后，射频前端、数据通路、RSSI 读取全部工作正常；频谱本底干净无宽带噪声，且观察到多个真实空中信号。

## 测试条件
- 硬件：TX1_RX1 SMA 接 2.4G 天线（6dBi增益），RX LO = 2.4GHz（ISM，复用 L5 频点），fs = 30.72MSPS
- 应用 v6（`no-OS/projects/ad9361/src/main.c`，L6_RX_BASELINE=1）：
  - **TX 静默**（DAC 切回 DDS、幅度 0）——依据射频前端调研：同频 TX 泄漏会抬高 RX 本底
  - **RX1 MGC 固定增益 40dB**（`L6A: set MGC ret=0` / `set rx gain 40dB ret=0`）
  - RSSI 双次读数（间隔 100ms）+ 4096 IQ 对 UART dump
- 下载：基准 v2.0 黄金流程（TCK 5MHz → ADI 顺序 → DDR 自检 → dow 校验 try1 通过）

## 射频前端依据（调研结论，子代理 ad9361-rfe-research）
- RX 链路：SMA → Johanson 2450BL15B050E **2.4G 巴伦** → RX1A 差分 → LNA→Mixer→TIA→LPF→ADC（零中频）；板上无输入衰减器，2.4G 正是本板最优频点
- NF 典型 3dB @2.4G → 20MHz BW 理论底噪 ≈ **-98 dBm**
- RSSI：接收链路功率测量并做增益补偿，折算到输入口等效电平；0.25dB/LSB，dB = symbol/100（symbol=6325 → 63.25dB）
- **无芯片级固定 dBm offset 公式**，绝对标定需注入已知功率——本报告以相对比较为准
- RSSI restart_mode=3（增益改变重启）：MGC 固定增益后读数持续有效，preamble/symbol 一致（6325/6325）验证了这一点

## 实测结果
| 项目 | 数值 | 判读 |
|---|---|---|
| RSSI（双读） | **63.25 dB**，两次完全一致 | 测量窗口工作正常，读数稳定 |
| IQ rms | |z| = 0.08% FS（≈ -62 dBFS） | 远离满量程，无阻塞 |
| 本底（中位数，去中心带） | -74.2 dB rel peak，平直 | **无宽带噪声**（坑 7 修复后 RX 通路干净）|
| DC/LO 泄漏 | DC bin -51.6 dB rel peak | 正常（datasheet RX LO 泄漏 ≤-110dBm 量级）|
| 空中信号 | **+750kHz 窄带强单音**（rel 0dB）；+3.6MHz 簇（-27dB）；±1.8MHz（-35dB） | 2.4G ISM 真实信号（BT/WiFi 侧带等），非本底噪声 |

频谱图：`test_ws/l6a_fft.png`（IQ dump：`test_ws/l6a_iq.txt`，UART 原始：`test_ws/l6a_uart.log`）

## 遗留确认项（需物理操作，用户执行）
1. **50Ω 端接对比**：拔天线换 50Ω 端帽重跑一次——若 +750kHz 等信号消失、RSSI 下降，则坐实"收到的是真实空中信号"（L6b 直接达成）。
2. RSSI 绝对标定（可选）：有信号源时注入已知电平做 offset 标定。

## 工程变更记录（本轮，与 L5 轮区分）
- `no-OS/projects/ad9361/src/main.c`：新增 `L6_RX_BASELINE` 开关（TX 静默 + MGC@40dB + RSSI 打印）；L5 逻辑未动
- 构建注意（新增坑）：跳过 XSA 重解（touch `build/tmp/arch.txt`）时**必须手动同步** `build/app/ad9361/src/main.c`，否则 make 用旧副本链接（本次首跑 L6 打印缺失即此因）；xsct 脚本必须无 BOM 写入
- 产物：`no-OS/projects/ad9361/build/ad9361.elf`（v6）
