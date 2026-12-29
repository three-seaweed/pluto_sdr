# 阶段4B：蓝牙 BLE

> 目标：用 SDR 采集、解析并最终自收自发 BLE 信号 —— 从电磁波到协议栈的完整打通。

## 5.1 BLE 射频基础（先学再动手）

- BLE 在 2.4GHz，GFSK 调制，1M symbol/s（LE 1M PHY）
- 40 个信道：37 个数据信道 + **3 个广播信道（37=2402MHz, 38=2426MHz, 39=2480MHz）**
- 广播包是"不用配对就能收到"的部分，适合 SDR 实验入门
- AD9361 覆盖 2.4GHz ISM 频段无压力；注意 GFSK 解调本质是 FM 解调的数字版

## 5.2 被动接收：抓 BLE 广播包（第 1–2 周）

两条路线（推荐先 A 后 B）：

**路线 A：GNU Radio flowgraph**
- AD9361 Source（2–4MS/s，中心频率 2426MHz，能覆盖 37/38/39 三个广播信道附近）→ 频偏校正 → **GFSK Demod（Quadrature Demod + 时钟恢复 + 判决）** → 白化（dewhitening）→ 访问地址匹配（0x8E89BED6）→ CRC24 校验 → PDU 解析
- 配合手机 App（如 nRF Connect）在旁边发广播，验证能否解出设备名

**路线 B：现成工具**
- JiaoXianjun/BTLE（GitHub）：SDR 接收 BLE 广播并可用 `btle_rx` 工具解码，matlab 目录含算法评估脚本
- Wireshark + `btle` 插件：把解出的字节流喂给 Wireshark 显示协议树

## 5.3 主动发射：发送 BLE 广播包（第 2–3 周）

- 用 BTLE 仓库的 `btle_tx`（支持 HackRF，需要移植到 libiio/AD9361——这本身就是一个很好的练手项目，把样本格式改写即可）
- 用手机 BLE 扫描 App 验证：看到你自定义名字的虚拟设备 = 成功
- 例：发送带 `LOCAL_NAME09-SDR/Bluetooth/Low/Energy` 的 DISCOVERY 广播

## 5.4 理解协议栈（第 3–4 周）

对照你解出的字节逐字段拆解：
- 广播包结构：Preamble → Access Address → PDU（Header + Payload）→ CRC
- PDU 类型：ADV_IND / ADV_NONCONN_IND / SCAN_REQ / CONNECT_IND…
- 进阶：跳频（信道映射）、连接态抓包（较难，涉及配对后 AA 变化，可参考 ICE9 sniffer 思路）
- 教学系列：《[SDR] 蓝牙专项教程——从 0 到 1 基于SDR编写蓝牙协议栈》（cnblogs.com/zjutlitao/p/18802612，含 BLE 收发全系列 + 代码仓库）

## 5.5 选修项目

- RSSI 测距/存在检测：广播 RSSI + 路径损耗模型
- BLE 与 WiFi 共存观测：2.4GHz 频谱上同时看 WiFi 与 BLE 的占用（跳频图案可视化）
- 用板卡双通道同时收 BLE + 解码

## 参考资源

- BTLE 项目：https://github.com/JiaoXianjun/BTLE
- 蓝牙专项教程系列：https://www.cnblogs.com/zjutlitao/p/18802612
- Wireshark BLE 解析（支持 btle linktype）
- 蓝牙核心规范（Bluetooth Core Specification）Access Address / PDU 章节
