# ZYNQ + AD9361 软件无线电学习方案（总览）

> 适用平台：ZYNQ 板卡 + AD9361 射频收发器（适配已完成）
> 目标：系统掌握软件无线电（SDR）使用，实践现代通信方式：WiFi、蓝牙、BPSK/QPSK、信道优化、现代信道编码等。
> 本文档是学习路线总览，各专题细节见同目录下的分册文档。

## 一、你的硬件能做什么

AD9361 覆盖 70 MHz – 6 GHz，每通道最高 56 MHz 瞬时带宽，12-bit ADC/DAC，2T2R。这意味着：

- **频段覆盖**：FM 广播（~100MHz）、ADS-B（1090MHz）、ISM 433/868/915MHz、蓝牙 2.4GHz、WiFi 2.4/5GHz、LTE B1/B3/B7/B41 等
- **能力上限**：完整的 OFDM 收发（WiFi 物理层）、BLE 收发、PSK/QAM 单载波系统、信道估计与均衡实验、LDPC/Turbo 编译码
- **架构**：ARM（Linux + IIO 驱动）跑应用与算法，FPGA 跑数字上下变频与加速 —— 典型的软硬件协同 SDR

## 二、学习路线总图（建议 5 个阶段，约 4–6 个月）

```
阶段0 环境与工具链 ──► 阶段1 感知与采集 ──► 阶段2 数字调制收发
   (1-2周)              (2-3周)              (4-6周)
                                                │
        ┌───────────────────────────────────────┘
        ▼
阶段3 信道与编码 ──► 阶段4 标准协议实战（WiFi / BLE / 蜂窝）
  (3-4周)                (4-8周，可长期深入)
```

| 阶段 | 内容 | 对应分册 | 关键产出 |
|---|---|---|---|
| 0 | GNU Radio、libiio/IIO、IIO Oscilloscope、PYNQ、主机-板卡数据通路 | [01_环境与工具链.md](01_环境与工具链.md) | 板卡 IQ 采集/回放跑通 |
| 1 | 频谱感知、FM 接收、ADS-B、频谱监测仪 | [02_感知与信号采集.md](02_感知与信号采集.md) | 实时频谱仪 + 实际信号解调 |
| 2 | BPSK/QPSK/16QAM 收发、星座图、定时/载波同步 | [03_数字调制收发.md](03_数字调制收发.md) | 板对板 QPSK 无线链路 |
| 3 | AWGN/多径信道、信道估计与均衡、卷积码/LDPC/Turbo | [04_信道_同步_编码.md](04_信道_同步_编码.md) | 带编码的完整链路 + BER 曲线 |
| 4 | OFDM/WiFi（openwifi）、蓝牙 BLE、可选 srsRAN 蜂窝 | [05_WiFi与OFDM.md](05_WiFi与OFDM.md)、[06_蓝牙BLE.md](06_蓝牙BLE.md)、[07_进阶项目.md](07_进阶项目.md) | 自建 WiFi/BLE 链路或嗅探器 |

## 三、学习方法论（重要）

1. **仿真先行**：每个专题先在 GNU Radio / MATLAB 纯仿真跑通，再上板。
2. **环回递进**：有线环回 → 无线环回（同一板卡 TX→RX）→ 板对板无线。
3. **每次实验留下三样东西**：flowgraph/代码、截图（频谱/星座图/BER 曲线）、实验笔记（记录参数与现象）。
4. **量化验证**：用误码率（BER）曲线对照理论（如 QPSK 理论 BER），而不是"看起来能通"。
5. **合法合规**：只在自己控制的频段/功率实验，2.4G ISM 低功率发射通常可行；监听他人流量在多数地区受法律限制，仅在自己搭建的网络上抓包分析。

## 四、核心工具与项目清单（速查）

| 工具/项目 | 用途 | 链接 |
|---|---|---|
| GNU Radio + GRC | 图形化信号处理流图开发 | wiki.gnuradio.org |
| libiio / IIO Oscilloscope | AD9361 驱动与调试 | github.com/analogdevicesinc/libiio |
| gr-iio | GNU Radio 的 AD9361/Pluto 源/汇块 | github.com/analogdevicesinc/gr-iio |
| openwifi | ZYNQ+AD9361 上的开源 802.11a/g/n 全栈 | github.com/open-sdr/openwifi |
| PYNQ / PynqSDR | Python 调用 FPGA 逻辑做 SDR 实验 | pynq.io |
| DragonOS | 预装全套 SDR 工具的 Linux 发行版 | github.com/DragonOS-Community (国内镜像可用) |
| srsRAN / Open5GS | 开源 4G/5G 基站与核心网（进阶） | srsran.com |
| BTLE (JiaoXianjun) | SDR 收发 BLE 广播包 | github.com/JiaoXianjun/BTLE |
| MATLAB Communications Toolbox | 信道编码/同步/OFDM 参考 & HDL 代码生成 | mathworks.com |

## 五、推荐教材与课程

- **《面向 Zynq-7000 SoC 的软件定义无线电原理及实现》**（何宾 等，电子工业出版社 2025）——**与你平台完全对口**，13 章覆盖 SDR 基础、正交调制、FEC、同步、信道估计与均衡、FM/FSK/BPSK/QPSK/OFDM/802.11a/ADS-B 实现，含 GNU Radio 与 Simulink 双平台。首选主教材。
- GNU Radio 官方 Guided Tutorials（免费，动手为主）
- MATLAB 官方课程 *Wireless Communications Systems Design with MATLAB and USRP*（单/多载波、turbo/LDPC、信道损伤、radio-in-the-loop）
- B 站《GNU Radio 系列教程》中文视频（含 PSK 与星座图专题）

## 六、里程碑自检清单

- [ ] 主机能通过 libiio/Eth 读写 AD9361 寄存器与 IQ 数据
- [ ] GNU Radio 能以 gr-iio 源块采集板卡 IQ 并画频谱
- [ ] 收到 FM 广播并解出音频
- [ ] 收到 ADS-B 飞机报文并显示航班
- [ ] 完成 BPSK→QPSK→16QAM 无线环回，观察星座图随 SNR 变化
- [ ] 实现训练序列信道估计 + 时域/频域均衡
- [ ] 卷积码 + Viterbi、LDPC 编译码跑通，画出 BER-SNR 曲线
- [ ] openwifi 在板卡上跑起来，两板互通 ping
- [ ] SDR 采集 2.4G 频段并识别/解析 BLE 广播包（Wireshark 显示）
- [ ] （可选）srsRAN + 板卡组成简易 LTE 小基站
