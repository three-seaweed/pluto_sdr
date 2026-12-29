# 阶段4A：OFDM 与 WiFi（openwifi 实战）

> 目标：从自建 OFDM 到运行开源 802.11 协议栈，完成"现代通信方式"最高价值的一站。

## 4.1 自建 OFDM 链路（第 1–2 周）

OFDM 是 WiFi/LTE/5G 的共同物理层基础，先自己搭一遍：

1. 仿真：QPSK 映射 → S/P 串并 → **IFFT（调制）→ 加循环前缀 CP → P/S → 上采样 → AWGN/多径信道** → 收端逆过程
2. 关键模块亲手实现（Python/GNU Radio 皆可）：
   - 基于训练符号的**符号定时同步**（Schmidl & Cox 算法）
   - **整数/小数频偏估计与校正**
   - **导频信道估计 + 逐子载波均衡**
3. 上板：板对板 OFDM 无线传输，观察多径环境（室内反射）下 OFDM 相比单载波的优势
4. 思考题：CP 长度 vs 抗多径 vs 开销的权衡；子载波数选择

## 4.2 802.11a 波形级实验（第 2–3 周）

- 用 MATLAB WLAN Toolbox（或 GNU Radio gr-ieee802-11）生成 802.11a 波形，从你的板卡发射；普通笔记本 WiFi 网卡可以收到吗？（这是检验物理层做得对不对的有趣方法）
- 反向：抓笔记本发出的 WiFi beacon（信道 1/6/11，20MHz 带宽），用自研接收机解调 —— 完整的"测 WiFi"实践

## 4.3 openwifi：开源 WiFi 全栈（第 3–6 周）★终极里程碑

**openwifi（github.com/open-sdr/openwifi）就是为 ZYNQ + AD9361 平台而生**的开源 802.11a/g/n softMAC 设计（Linux mac80211 驱动 + FPGA 物理层），你的硬件正是它的原生平台。

路线：
1. 按 openwifi 官方 README 构建镜像（或找适配你板卡的移植，社区有 ADRV9361-Z7035 等移植参考）
2. 板卡作为一块 Linux WiFi 网卡：AP 模式 / STA 模式，`iw dev`、`iwconfig` 查看状态
3. 两块板互通：`ping`、`iperf3` 测吞吐
4. 抓包分析：板卡上 `tcpdump`/Wireshark 看 802.11 管理帧、 Beacon、握手过程
5. 进阶实验（openwifi 的特色）：
   - CSI（信道状态信息）提取 → 感知实验
   - 动态速率自适应观察（RSSI 变化时 MCS 切换）
   - 修改驱动/FPGA 参数做你自己的 MAC 实验研究

> 注意：openwifi 构建链路较长（Vivado/PetaLinux），如果与你的板卡不完全匹配，可先做 4.1/4.2 的波形级 WiFi，openwifi 移植作为长期项目。

## 参考资源

- openwifi 项目：https://github.com/open-sdr/openwifi（含详细构建文档）
- openwifi 在 ADRV9361-Z7035 + PetaLinux 2025.1 的移植示例（ez.analog.com 论坛帖，含三个公开仓库）
- gr-ieee802-11：github.com/bastibl/gr-ieee802-11（GNU Radio 的 802.11a/g/p 收发）
- 教材：《面向 Zynq-7000 SoC 的软件定义无线电原理及实现》第 11 章（OFDM Simulink 实现）、第 12 章（802.11a MATLAB 实现）
- MATLAB WLAN Toolbox 示例：*Transmit and Receive WLAN Signals Using AD9361/AD9364*（mathworks.com/soc examples）
- PynqSDR 相关文章提到用 openwifi 抓包、PYNQ 框架发送/接收 HDMI 视频的案例（eetrend.com/content/100593070.html）
