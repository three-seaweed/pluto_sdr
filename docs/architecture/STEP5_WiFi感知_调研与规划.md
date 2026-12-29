# STEP 5 WiFi 感知：寝室空间/物体感知 调研与规划（2026-11-26）

> 前置：G1 已 PASS（Linux/IIO 数据通路就绪，RX-only WiFi 三信道扫描成功）。
> **硬约束（用户铁律）**：只收不发（无 TX 照明，全部依赖环境 AP 作机会照明源）；RX1 单天线；无 RSSI 绝对标定（全部相对量）。
> 本文回答：用 WiFi（被动）能否测寝室空间大小、能否感知床/桌/阳台/椅子等物体。

## 1. 一句话结论

**"动"可测，"静"难测；"尺寸"只能研究级近似，不能当尺子。**
被动 WiFi 对**运动的人/物**（存在检测、活动、大致方位）有成熟开源+论文支撑；对**静态物体**（床、桌子、椅子）只能靠"它们对多径的固定扰动 + 差分/扫描对比"间接感知；对**房间尺寸**，单接收机无源条件下没有直接测距自由度（ToF 需已知发射时刻/双向 RTT，都违反只收不发），只能走"移动接收 + RSSI 场图 + 几何反演"的研究性路线（米级精度）。

## 2. 调研清单（开源仓库与论文）

### 2.1 数据获取类（决定我们能拿到什么数据）

| 名称 | 内容 | 与本项目的相关性 |
|---|---|---|
| [espressif/esp-csi](https://github.com/espressif/esp-csi) | ESP32 官方 CSI + 存在检测示例 | 算法思想可移植；平台不同 |
| [nexmonster/nexmon_csi](https://github.com/nexmonster/nexmon_csi) | Broadcom 树莓派 CSI 固件补丁 | 对照数据源 |
| [bastibl/gr-ieee802-11](https://blog.csdn.net/gitblog_00084/article/details/154559627)（项目主页见 CSDN 指南） | GNU Radio 完整 802.11a/g PHY/MAC，LTS 导频做逐子载波信道估计 | **关键**：FMCOMMS3 30.72MSPS 可覆盖 20MHz 信道，接上即可每包提取 64 子载波 CSI（LTS 估计在 `ofdm_equalizer`/`sync_long` 块内） |
| XianweiWang/gr-802.11-csi | 在 gr-ieee802-11 基础上的 CSI 提取分支 | 直接参考实现 |
| [jmfriedt/passive_radar](https://github.com/jmfriedt/passive_radar) | GNU Radio 被动雷达（含 GRCon 2020 静态发射/静态接收 WiFi 雷达成图） | 被动多普勒处理链参考 |

### 2.2 单接收机被动感知（我们约束下的核心文献）

| 论文 | 结论要点 |
|---|---|
| [Passive WiFi Radar for Human Sensing Using A Stand-Alone AP（Bristol, Piechocki 等, 2020, 118+ 引）](https://research-information.bris.ac.uk/en/publications/passive-wifi-radar-for-human-sensing-using-a-stand-alone-access-p) | **单接收机**被动 WiFi 雷达：不用参考接收通道，用信号重构代替 → 正是我们"一根天线"约束的可行性证明 |
| [SiWiS: Fine-grained Human Detection Using Single WiFi Device（MobiCom 2024）](https://inss.egr.msu.edu/papers/song24_mobicom_siwis.pdf) | 单设备做类雷达相干多普勒：自消除 + 信道校准 |
| [WiDFS: Single-Target Real-Time Passive WiFi Tracking（arXiv 2109.06006）](https://arxiv.org/html/2109.06006v1) | CSI 多普勒实时单目标跟踪 |
| [A Taxonomy of WiFi Sensing: CSI vs Passive WiFi Radar（UCL）](https://discovery.ucl.ac.uk/10110406/1/Li%282020%29_A%20Taxonomy%20of%20WiFi%20Sensing%20CSI%20vs%20Passive%20WiFi.pdf) | CSI 单链路 vs 被动雷达两条路线的系统比较 |
| [WiFi Radar: Enabling Sensorless Sensing（清华）](https://tns.thss.tsinghua.edu.cn/~yangzheng/files/wifi-radar-OSU-IIT.pdf) | 被动人体感知全景（检测/计数/定位/跟踪/识别） |
| [Detection of presence and number of persons by a Wi-Fi passive radar（arXiv 2308.06773）](https://arxiv.org/html/2308.06773v2) | 房间/多房间几何下的人数检测实验设计 |
| [Occupancy Detection and People Counting Using WiFi Passive Radar](https://www.researchgate.net/publication/347376291_Occupancy_Detection_and_People_Counting_Using_WiFi_Passive_Radar) | 在室人数计数 |
| [Wi-Fi Band Passive Biomedical Doppler Radar（2023）](https://par.nsf.gov/servlets/purl/10419576) | 2.4G 被动多普勒对呼吸/心跳级微动的灵敏度上限 |

### 2.3 空间几何/静态物体（最难的路线）

| 论文 | 结论要点 |
|---|---|
| [Structure from WiFi (SfW): RSSI-based Geometric Mapping（arXiv 2403.02235, 2024）](https://arxiv.org/abs/2403.02235) | **移动接收** + RSSI 场测量 + k-visibility 几何反演 → 室内边界/布局估计（米级、研究级） |
| [Inverse k-visibility（arXiv 2408.07757, 2024）](https://arxiv.org/abs/2408.07757) | SfW 后续：自由空间识别 |
| [Mostofi 实验室 X-Ray Vision with WiFi（UCSB）](https://web.ece.ucsb.edu/~ymostofi/SeeThroughImaging.html)（代表作 [3D Through-Wall Imaging with UAVs, IPSN 2017](https://web.ece.ucsb.edu/~ymostofi/papers/IPSN17_KaranamMostofi.pdf)） | RSSI 场层析成像看穿墙体/重建布局——需要**多点采样或移动平台** |
| [Geometry optimization for WiFi-based indoor passive radar](https://www.semanticscholar.org/paper/3e59827f99327c5d13665d1434f36f654ccdc695) | 被动雷达接收机布位几何优化 |
| [Multipath Triangulation（MobiSys 2018）](https://www.elahe.web.illinois.edu/Elahe%20Soltan_files/papers/MobiSys18_MonoLoco_CameraReady.pdf) | 多径三角化做分米级定位/映射 |
| 注：WiTrack/WiVi/RF-Capture（MIT）为 FMCW 主动照明，**违反只收不发，不适用**（列为反面参照） | — |

## 3. 按约束分层的可行性

| 层 | 任务 | 可行性 | 依赖 |
|---|---|---|---|
| L1 存在/活动检测 | 宽带能量/包络统计时序 → 人在寝室与否、活动强度 | **高**（纯能量域，当前硬件即可） | 无新依赖，iio_readdev 就够 |
| L2 被动多普勒 | 帧同步 + OFDM 符号间相位差 → 多普勒谱（方向/速度指纹）→ 人/物移动检测 | **中**（Bristol 重构法/SiWiS 自消除，单通道已证明） | 需 OFDM 包边界粗同步（相关峰检测 LTS 即可，不必全解码） |
| L3 CSI 序列 | gr-ieee802-11 解码 → 每包 64 子载波 CSI → 呼吸/微动/跨位置指纹 | **中**（开源成熟，G3 GNU Radio 顺路） | GNU Radio 环境（本就是 G3 内容） |
| L4 空间尺寸/静态物体 | 移动接收 + 多位置 RSSI 场图 → k-visibility/层析反演边界与大物体（床/桌）轮廓 | **低-中（研究级）**：能出"布局近似图"，不能出尺子精度 | L3 + 可移动的板卡+天线 + 标注过的寝室平面草图做真值 |

**静态物体感知的物理解释**（为什么难）：床/桌子/椅子静止时对信道的贡献是**固定的多径分量**，单接收机单点看它"长得像空气"——只有三种办法：① 差分（挪动它前后对比 CSI/RSSI）；② 人走动时它作为"反射体的背景"改变多径统计（间接）；③ 移动接收扫描场分布（Mostofi/SfW 路线）。阳台同理——它是"多径几何的边界条件"，不是可检测目标。

## 4. 推荐执行路线（P0→P4）

### P0 数据通路 ✅（G1 已完成）
RX-only 采集/调谐/回传链路全部就绪。

### P1 存在检测 demo（预计 1-2 个会话）
- 帧采集：对最强 AP 信道（ch11 的 2470M AP 或 ch6 的 2445M AP）连续采 ~30s（分段 iio_readdev，SD 常驻后不再受串口带宽限制）
- 特征：每 100ms 窗的能量均值/方差 + 包络突发性（L6b 已见 0.3-0.5 的 env std/mean 指纹）
- 判据：寝室有人走动 vs 无人静止，能量方差与突发指数显著分层（对照实验：人离开寝室再采 30s）
- 产出：`test_ws/STEP5_P1_存在检测报告.md`

### P2 被动多普勒谱（P1 之后）
- 用 LTS 自相关粗同步定位每个 OFDM 包 → 包内符号间相位差 → 多普勒-时间谱（STFT）
- 对照 Bristol/SiWiS 的谱形态（人走动 ~5-50Hz 多普勒）
- 判据：走动段谱能量显著高于静止段；能区分"走向板卡/远离板卡"

### P3 CSI 管线（并入 G3 GNU Radio）
- PC 侧 GNU Radio + gr-ieee802-11 接 FMCOMMS3（ethernet 或先行离线回放 bin）
- 每 WiFi 包输出 64 子载波 CSI 序列 → 数据集积累
- 判据：连续解码出 AP 信标包，CSI 时间序列可绘制

### P4 寝室几何实验（研究性，P3 之后）
- 板卡+天线沿 3-5 条路径移动（床边/桌边/门口/阳台口），每位置采 RSSI 场样本（对同一组 AP）
- k-visibility/Rytov 场图反演 → 寝室边界+大物体（床、桌）近似轮廓图
- 真值：手工画寝室平面草图对照；判据=定性吻合（米级）
- **预期管理**：这是论文复现级实验（SfW），不是测量工具

## 5. 风险与预案

| # | 风险 | 预案 |
|---|---|---|
| 1 | 环境AP发包稀疏（信标 102ms 间隔但数据包不定） | P1 先用能量域绕开包依赖；P2/P3 选信标最密的信道 |
| 2 | 采样钟与 AP 非相干（CFO/漂移污染多普勒） | Bristol 重构法/包内自差分（SiWiS），CFO 用 LTS 估计逐包扣除 |
| 3 | 板上算力不足实时处理 | 采集落盘（SD 常驻后）、PC 离线处理为主 |
| 4 | 只有一根天线 → 无空间自由度 | L2 用信号重构补参考通道；不承诺角度分辨率 |
| 5 | 无标定 → 绝对量不可信 | 全部用相对量/差分/统计特征表述结论 |

## 6. 里程碑挂接

- 主计划《AD9361_ADI迁移实施计划.md》STEP 4 G1 已打勾；本文件为 STEP 5 规划文档
- G2（ad9361-iiostream）→ P1 采集工程化；G3（GNU Radio）→ P3 CSI 管线，两条既有路线与感知路线合流
