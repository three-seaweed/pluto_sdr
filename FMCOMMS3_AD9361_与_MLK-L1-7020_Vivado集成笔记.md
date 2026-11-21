# AD-FMCOMMS3-EBZ (AD9361) × 米联客 MLK-L1-CZ06-7020 (Zynq XC7Z020) FMC_LPC 集成笔记

> 整理日期：2026-10-16
> 资料来源：`ad9361.pdf`（Rev. G 数据手册）、`AD-FMCOMMS3-EBZ Schematic.pdf`（Rev. A, 2013-10/2018-07）、
> 米联客 MLK-L1-CZ06-7020 底板/核心板原理图与硬件手册、ADI Wiki/公开资料。
> 引脚映射经 底板FMC页 ↔ 底板连接器网络 ↔ 核心板Zynq符号 三条独立路径交叉验证。
> 标注 ⚠ 的为需要在实板上确认的事项。

---

## 0. 系统总览

```
                       FMC LPC (VITA 57.1, J19)
  ┌─────────────┐   LA00~LA33/CLK0/SCL/SDA/电源    ┌──────────────────┐
  │ AD-FMCOMMS3 │ ─────────────────────────────────▶│ MLK-L1-CZ06-7020 │
  │  (AD9361)   │   LVDS 数据口 + SPI + GPIO + I2C  │  XC7Z020 CLG484  │
  └─────────────┘                                    └──────────────────┘
   接口要点：                                       关键 bank 分配：
   · LVDS DDR 6bit TX + 6bit RX + DATA_CLK/FB_CLK    · FMC LA 全部 → bank34/35（均为 HR bank）
     + TX_FRAME/RX_FRAME（差分）                     · VCCO(34/35) = VADJ，跳线可选 1.8/2.5/3.3V
   · 4线 SPI（寄存器配置，≤50MHz）                   · FMC SCL/SDA → bank13（固定 3.3V）
   · 控制GPIO：ENABLE/TXNRX/RESETB/EN_AGC/SYNC_IN/   · FMC PRSNT → bank33（3.3V）
     CTRL_IN[3:0]/CTRL_OUT[7:0]                     · 底板 100MHz PL 时钟 → Y18（bank33 MRCC）
   · I2C：AD7291 监控 + M24C02 EEPROM
   · 电源：12V/3.3V/VADJ 均由底板提供；PG_C2M 使能整板 ⚠
```

**三个决定性的硬件配置结论（先看这个）：**

| # | 结论 | 原因 |
|---|------|------|
| 1 | **底板跳线 J2 (VCC_ADJ) 必须放 2.5V 档** | 7 系列 HR bank 的 LVDS **输出**（TX_D/TX_FRAME/FB_CLK）只支持 VCCO=2.5V（LVDS_25）；AD9361 LVDS 模式 VDD_INTERFACE 允许 1.71~2.625V，2.5V 在范围内。若放 1.8V 档，FPGA 的 TX 侧 LVDS 输出无法合法实现 |
| 2 | **PG_C2M（FMC D1）由 PL 引脚 Y21 经 R556(0Ω,贴装) 驱动——bitstream 必须把 Y21 拉高，否则 FMCOMMS3 完全不上电** | 已核实底板原理图 P19：PG_C2M→网络 PWRCTL1_FMC_PG_C2M→R556(0R)→B33_L9_N=Y21（bank33，3.3V）；另有 R555(0R/NC)→测试点 MR（不贴）。无需飞线，但上电由固件控制：加载 bitstream 前 Y21 无驱动，子卡保持断电（安全）；程序第一步即置 Y21=1 |
| 3 | **时钟自给自足，底板无需提供 FMC 时钟** | FMCOMMS3 板载 40MHz 晶体（EPSON TSX-3225）接 AD9361 XTALP/N，用片内 DCXO 校准；FPGA 侧使用 AD9361 送出的 DATA_CLK（LA00）即可 |

---

## 1. AD9361 芯片使用总结（数据手册要点）

### 1.1 定位
**RF Agile Transceiver™**：零中频（直接变频）2×2 MIMO 射频收发机，单芯片集成 RF 前端 + 混合信号基带 + 频率合成器 + 可配置数字接口（LVDS/CMOS），面向 FPGA/基带处理器。应用：点对点微波、小基站、通用 SDR。

### 1.2 核心规格
| 参数 | 数值 |
|---|---|
| 频率范围 | RX LO **70 MHz ~ 6.0 GHz**；TX LO **46.875 MHz ~ 6.0 GHz** |
| 通道 | **2 收 2 发**（RX 每通道 3 个差分输入 A/B/C，>3GHz 时 B/C 性能降级；TX 每通道 2 个差分输出） |
| 制式 | TDD / FDD（FDD 隔离已内置） |
| 信号带宽 | 200 kHz ~ **56 MHz** |
| 数据采样率 | 约 615 kSPS ~ 61.44 MSPS（LVDS 2R2T 全总线 DDR 时 **DATA_CLK = 4×采样率**，见下方勘误） |
| RX 增益 | 最大 ~74 dB，1 dB 步进；独立双通道 AGC（快/慢）+ RSSI（100dB 量程，±2dB） |
| TX 功控 | 90 dB 范围，0.25 dB 步进；最大输出 ~+8 dBm@800MHz |
| 典型性能 @2.4GHz | RX NF 3dB、RX EVM −42dB；TX EVM −40dB、TX 噪声底 −156dBm/Hz@90MHz 偏移 |
| LO 步进 | 2.4 Hz（fractional-N，40MHz 参考） |
| ADC/DAC | 每通道 12-bit Σ-Δ ADC / 12-bit DAC + 128-tap 可编程 FIR + 多级抽取/插值 |
| 封装/温度 | 144球 CSP_BGA 10×10mm；−40~+85°C（AD9361BBCZ） |
| RF 输入极限 | **峰值 2.5 dBm（绝对最大）——接天线/信号源务必注意** |

### 1.3 数字数据接口（本设计用 LVDS 模式）
信号（全部差分，内部集成 100Ω 端接）：

| 信号 | 方向 | 功能 |
|---|---|---|
| DATA_CLK_P/N | AD9361→FPGA | RX 数据时钟（**勘误：2R2T 全总线模式 = 4×采样率**，61.44MSPS→245.76MHz），占空比 45~55% |
| RX_FRAME_P/N | AD9361→FPGA | RX 帧指示（电平模式或 50% 脉冲模式） |
| FB_CLK_P/N | FPGA→AD9361 | TX 数据定时参考，**必须与 DATA_CLK 同频同占空比** |
| TX_FRAME_P/N | FPGA→AD9361 | TX 突发起始（上升沿） |
| RX_D[5:0]_P/N | AD9361→FPGA | RX IQ 数据，12bit/样本 DDR |
| TX_D[5:0]_P/N | FPGA→AD9361 | TX IQ 数据，12bit/样本 DDR |

LVDS 时序（FPGA 约束用）：
- 接口电平：VDD_INTERFACE = 1.71~2.625V（LVDS 模式）；输出差分摆幅 150mV 典型（75mV 步进可编程），共模 1.2V；输入共模 825~1575mV，阈值 ±100mV
- **DATA_CLK→RX 数据延迟 0.25~1.25 ns**（set_input_delay 依据）
- **TX 数据对 FB_CLK：setup ≥1ns、hold ≥0ns**（在 AD9361 端；set_output_delay 依据）
- 接口最小周期 4.069ns（=245.76MHz 上限）——**勘误**：2R2T 全总线 DDR 下每时钟周期传 12bit=一个 I 或 Q，ch1-I/ch1-Q/ch2-I/ch2-Q 交织共 4 周期/组，故 **DATA_CLK=4×fs**；61.44MSPS 时 DATA_CLK=245.76MHz 恰在接口上限（ADI 在同为 xc7z020 的 ZC702 上量产验证过此点）

### 1.4 时钟架构
- 参考时钟：**XTALN 单端注入 20~80MHz**（0.8~1.3Vp-p 交流耦合）或 **XTALP/N 接 19~50MHz 晶体**（本板用此方式，40MHz）
- **DCXO**：片上可变电容微调晶体频差 + 温补（驱动里做校准）
- BB PLL：700~1400MHz，分频产生 ADC/DAC 时钟、DATA_CLK、帧信号
- RF PLL：RX/TX 各一个 fractional-N（VCO+环滤全集成）；另有外部 LO 注入脚（不用时接地）
- **CLK_OUT**：可输出参考时钟缓冲/ADC 时钟分频（本板引到 FMC CLK0_M2C_P）
- SYNC_IN：多片同步（本板引到 FMC，单卡接地/驱动低）

### 1.5 SPI 控制接口
- 4 线（SPI_ENB/CS 低有效、SPI_CLK、SPI_DI/MOSI、SPI_DO/MISO）或 3 线；**Mode 0（CPOL=0,CPHA=0）**
- 时钟周期 ≥20ns（**≤50MHz**）；ENB 到首沿 setup 1ns
- 帧格式：24bit = 6bit 指令(方向+字节数) + **10bit 寄存器地址**（直接寻址，0~1023）+ 8bit 数据；支持 LSB-first（多字节写地址自增）

### 1.6 控制 GPIO（电平=VDD_INTERFACE=VADJ）
| 引脚 | 方向 | 功能 |
|---|---|---|
| RESETB | 入(9361) | **异步复位，低有效**（板内 10k 上拉） |
| ENABLE | 入 | ENSM 实时推进（脉冲或电平） |
| TXNRX | 入 | 低=RX 方向 / 高=TX 方向；FDD 独立模式下重映射为 TX 通路门控 |
| EN_AGC | 入 | AGC 手动增益变化触发 |
| CTRL_IN[3:0] | 入 | 边沿检测：实时改 RX/TX 增益索引 |
| CTRL_OUT[7:0] | 出 | 可编程监控输出（增益、校准标志、ENSM 状态等，可作中断） |
| GPO[3:0] | 出 | 3.3V 耐压通用输出（**本板未接 FMC**，仅测试排 P202） |

ENSM 状态机：Wait→Sleep→Alert(仅合成器开)→RX/TX/FDD；SPI 慢速推进或 ENABLE/TXNRX 引脚实时控制（推荐后者做帧定时）。

### 1.7 电源（子卡自己生成，仅需 FMC 三轨输入）
| 轨 | 电压 | 供电对象 |
|---|---|---|
| 1.3V（内部拆 A/B 两组 LDO） | 1.267~1.33V | 数字核+全部模拟（RX/TX RF、LO、合成器、BB、VCO 经内部 LDO→1.1V） |
| VDD_INTERFACE | 1.8V 标称（LVDS 1.71~2.625V） | 全部数字 IO（SPI/数据口/GPIO）= **VADJ** |
| VDD_GPO | 2.5~3.3V | GPO/AUXDAC（=FMC 3P3V） |
功耗典型：2.4GHz FDD 2R2T/20MHz@+7dBm 时 1.3V 轨 ~1050mA；整卡 12V 输入 <1A。

### 1.8 上电→收发流程（归纳）
1. 上电（VADJ/12V/3.3V 就绪，PG_C2M 使能）→ RESETB 低脉冲
2. 40MHz 晶体起振，DCXO 校准
3. SPI 初始化：接口模式（LVDS/DDR/数据排序）→ BB PLL → RF PLL → 增益表/AGC → FIR
4. ENSM 推进到 Alert（等 PLL 锁定）→ RX/TX/FDD
5. 校准（RX BB/RF DC、正交校正、TX 自校准）+ AGC
6. 数据收发（DATA_CLK/RX_FRAME 收；FB_CLK/TX_FRAME 发）
详细寄存器流程见 **UG-570**（AD9361 User Guide）。

---

## 2. AD-FMCOMMS3-EBZ 板卡要点（原理图提取）

### 2.1 电源树
```
FMC 12V ──R301 10Ω──► ADP2164 Buck ──► 1.8V ──► ADP1755 LDO×2 ──► 1.3V_A / 1.3V_B
                                              └──► VDDD_DIG(数字1.8V，磁珠滤波)
FMC VADJ ──磁珠──► VDD_INTERFACE（=AD9361 全部数字IO电平）
FMC 3P3V ──磁珠──► VDDA_GPO
FMC 3.3VAUX ──► AD7291/EEPROM/LED（≤20mA）
使能链：PG_C2M → ADP2164.EN → 1.8V OK → LDO×2.EN → 1.3V OK
```
- ⚠ **PG_C2M 不拉高 = 整卡不上电**（ADI 图纸注明载板 10kΩ 上拉至 3.3V）
- I2C 上拉 R211/R212（2kΩ 至 3.3VAUX）**DNI 出厂不贴**——由载板提供上拉

### 2.2 时钟
- **Y101 = 40.000MHz 晶体**（EPSON TSX-3225，非 TCXO）直接接 XTALP/N，靠 DCXO 校准 → **无需外部时钟**
- J105 SMA "REFERENCE CLOCK INPUT" 经 C113（**DNI 默认不贴**）+R110 49.9Ω 接 XTALP：需要外参考时改焊 C113
- AD9361 CLK_OUT → FMC CLK0_M2C_P（H4，单端，N 脚空置）→ 可作 FPGA 时钟资源

### 2.3 监控/EEPROM（I2C @FMC SCL/SDA）
| 器件 | 地址(7bit) | 功能 |
|---|---|---|
| AD7291（8ch 12bit ADC） | **0x20**（AS0/AS1 可偏移，原理图细节不确定 ⚠） | 监测 1.8V/1.3V_A/1.3V_B/VDD_INTERFACE/3.3V 等轨+温度 |
| M24C02 EEPROM | **0x50**（GA0/GA1 设地理地址） | 板卡识别信息 |

### 2.4 RF 前端
| SMA | 功能 | 对应 AD9361 口 |
|---|---|---|
| J110 | RX1A INPUT | RX1A（经 TCM1-63AX+ 巴伦） |
| J111 | RX2A INPUT | RX2A |
| J112 | TX1A OUTPUT | TX1A（330nH×2 偏置 1.3V） |
| J113 | TX2A OUTPUT | TX2A |
无滤波器/衰减器/开关，纯直通；RX1B/C、RX2B/C、TX1B/TX2B 未使用。

### 2.5 特殊引脚（注意）
- **FMC D20 (LA17_P_CC) 被 ADI 接到 VDD_INTERFACE**、**C23 (LA18_N_CC) 接到 3.3VAUX**——供载板感知电平用。落到 Zynq 的 B19/C20 两脚，**Vivado 中保持不约束不用即可**（与所有 ADI 官方载板做法一致）

---

## 3. MLK-L1-CZ06-7020 侧关键信息

| 项目 | 内容 |
|---|---|
| FPGA | XC7Z020-**CLG484**-1I（Vivado 器件型号 `xc7z020clg484-1`，速度级以丝印为准） |
| DDR3L | 2×MT41K256M16 = **1GB/32bit/1066MHz**（PS DDR 控制器，Vivado 选 MT41K256M16RE-125） |
| FMC 信号 bank | **bank34**（LA00~LA16 + CLK0，18 对）+ **bank35**（LA17~LA33 + CLK1，16 对）——**全部是 HR bank**（7Z020 无 HP bank），VCCO 支持 1.2~3.3V |
| bank34/35 VCCO | = **FMC VADJ = CEP 接口电源 = 同 bank PL LED/按键电源**，由底板 3×2 跳线 **J2** 选 **1.8 / 2.5 / 3.3V** ⚠出厂默认档位文档未写，接卡前实测 |
| FMC SCL/SDA | **R7 / U7，bank13，固定 3.3V**——与子卡 3.3V I2C 天然兼容 |
| FMC PRSNT_M2C_L | AB14（bank33，3.3V）；子卡在位时为低 |
| FMC 3P3V/12V | 底板 3.3V（TPS563201）/ 12V（DC 输入）直接提供 |
| PG_C2M | **经 R556(0Ω贴装) → Zynq Y21（B33_L9_N，bank33，3.3V）**——固件驱动 Y21=1 给子卡上电（见第 0 节结论 #2）；R555(0R/NC)→MR 测试点不贴 |
| PL 时钟 | 底板 100MHz 有源晶振 → **Y18（bank33 MRCC，3.3V，不受 VADJ 影响）**，网络 PL_CLK |
| 其他 | FMC JTAG 脚（TCK/TMS/TDI/TDO）接底板 PL JTAG 链不可用作 GPIO；GA0/GA1 未接 Zynq |
| 供电 | DC 12V 输入；核心板 PG_1V35 使能底板电源（VADJ 后上电，满足 FMC 时序） |

**接卡后受 VADJ=2.5V 影响的同域资源**：CEP 扩展口、bank34 的 PL LED（按 3.3V 设计限流，2.5V 下略暗）/按键（高电平阈值注意）——无功能冲突，但不要在 CEP 上接 3.3V 外设。

---

## 4. 【核心交付】AD9361 ↔ Zynq 完整引脚映射与 XDC

映射 = FMCOMMS3 原理图（FMC 脚位）⋈ 米联客底板/核心板原理图（FMC→Zynq 管脚）。

### 4.1 LVDS 差分口（16 对，LVDS_25，VCCO=2.5V）

| AD9361 信号 | FMC 对 | Zynq P/N 脚 | bank/对名 | 方向 | 备注 |
|---|---|---|---|---|---|
| DATA_CLK | LA00_CC | **M19/M20** | B34_L13 (MRCC) | 入 | RX 域时钟，**必须时钟脚 ✓** |
| RX_FRAME | LA01_CC | **N19/N20** | B34_L14 (SRCC) | 入 | CC 脚 ✓ |
| RX_D0 | LA02 | P17/P18 | B34_L20 | 入 | |
| RX_D1 | LA03 | N22/P22 | B34_L16 | 入 | |
| RX_D2 | LA04 | M21/M22 | B34_L15 (DQS) | 入 | |
| RX_D3 | LA05 | J18/K18 | B34_L7 | 入 | |
| RX_D4 | LA06 | L21/L22 | B34_L10 | 入 | |
| RX_D5 | LA07 | T16/T17 | B34_L21 (DQS) | 入 | |
| FB_CLK | LA08 | **J21/J22** | B34_L8 | **出** | TX 参考时钟转发（ODDR） |
| TX_FRAME | LA09 | R20/R21 | B34_L17 | **出** | |
| TX_D0 | LA11 | N17/N18 | B34_L5 | **出** | |
| TX_D1 | LA12 | P20/P21 | B34_L18 | **出** | |
| TX_D2 | LA13 | L17/M17 | B34_L4 | **出** | |
| TX_D3 | LA10 | R19/T19 | B34_L22 | **出** | |
| TX_D4 | LA14 | K19/K20 | B34_L11 (SRCC) | **出** | |
| TX_D5 | LA15 | J16/J17 | B34_L2 | **出** | |

### 4.2 单端控制/SPI 口（LVCMOS25，bank34/35，VCCO=2.5V）

| AD9361 信号 | FMC 脚 | Zynq 脚 | bank | 方向 |
|---|---|---|---|---|
| ENABLE | LA16_P (G18) | **J20** | B34_L9 | 出 |
| TXNRX | LA16_N (G19) | **K21** | B34_L9 | 出 |
| EN_AGC | LA19_P (H22) | **G15** | B35_L4 | 出 |
| SYNC_IN | LA19_N (H23) | **G16** | B35_L4 | 出（单卡接地） |
| CTRL_OUT0/1 | LA20 (G21/G22) | **G20/G21** | B35_L22 | 入 |
| CTRL_OUT2/3 | LA21 (H25/H26) | **E19/E20** | B35_L21 | 入 |
| CTRL_OUT4/5 | LA22 (G24/G25) | **G19/F19** | B35_L20 | 入 |
| CTRL_OUT6/7 | LA23 (D23/D24) | **E15/D15** | B35_L3 | 入 |
| CTRL_IN0/1 | LA24 (H28/H29) | **A18/A19** | B35_L10 | 出 |
| CTRL_IN2/3 | LA25 (G27/G28) | **D22/C22** | B35_L16 | 出 |
| SPI_ENB(CS) | LA26_P (D26) | **F18** | B35_L5 | 出（板内 49.9Ω 串阻） |
| SPI_CLK | LA26_N (D27) | **E18** | B35_L5 | 出 |
| SPI_DI(MOSI) | LA27_P (C26) | **E21** | B35_L17 | 出 |
| SPI_DO(MISO) | LA27_N (C27) | **D21** | B35_L17 | 入 |
| RESETB | LA28_P (H31) | **A16** | B35_L9 | 出（板内 10k 上拉 VADJ） |

### 4.3 其他单端信号

| 信号 | FMC 脚 | Zynq 脚 | bank | IOSTANDARD | 说明 |
|---|---|---|---|---|---|
| CLK_OUT | CLK0_M2C_P (H4) | **L18** | B34_L12 (MRCC) | LVCMOS25 | AD9361 系统时钟输出（可选用） |
| SCL | C30 | **R7** | **bank13** | **LVCMOS33** | I2C 时钟（AD7291/EEPROM） |
| SDA | C31 | **U7** | **bank13** | **LVCMOS33** | I2C 数据 |
| PRSNT_M2C_L | H2 | **AB14** | bank33 | LVCMOS33 | 子卡在位=低（经 R492 0R） |
| **PG_C2M** | D1 | **Y21** | bank33 | LVCMOS33 | **FMC电源使能，固件输出高电平上电**（经 R556 0R） |
| （LA17_P） | D20 | B19 | bank35 | —不约束— | 子卡接 VDD_INTERFACE，留空 |
| （LA18_N） | C23 | C20 | bank35 | —不约束— | 子卡接 3.3VAUX，留空 |

### 4.4 可直接使用的 XDC 约束

```tcl
#=====================================================================
# AD9361 (AD-FMCOMMS3-EBZ) @ 米联客 MLK-L1-CZ06-7020 FMC_LPC (J19)
# 前提: 底板 J2 跳线 VADJ = 2.5V -> bank34/35 VCCO = 2.5V
# 器件: xc7z020clg484-1
#=====================================================================

#---------- LVDS 差分输入 (AD9361 -> FPGA), 内部100Ω端接 ----------
set_property -dict {PACKAGE_PIN M19 IOSTANDARD LVDS_25 DIFF_TERM TRUE} [get_ports data_clk_p]     ;# LA00
set_property -dict {PACKAGE_PIN N19 IOSTANDARD LVDS_25 DIFF_TERM TRUE} [get_ports rx_frame_p]     ;# LA01
set_property -dict {PACKAGE_PIN P17 IOSTANDARD LVDS_25 DIFF_TERM TRUE} [get_ports {rx_data_p[0]}]];# LA02
set_property -dict {PACKAGE_PIN N22 IOSTANDARD LVDS_25 DIFF_TERM TRUE} [get_ports {rx_data_p[1]}]];# LA03
set_property -dict {PACKAGE_PIN M21 IOSTANDARD LVDS_25 DIFF_TERM TRUE} [get_ports {rx_data_p[2]}]];# LA04
set_property -dict {PACKAGE_PIN J18 IOSTANDARD LVDS_25 DIFF_TERM TRUE} [get_ports {rx_data_p[3]}]];# LA05
set_property -dict {PACKAGE_PIN L21 IOSTANDARD LVDS_25 DIFF_TERM TRUE} [get_ports {rx_data_p[4]}]];# LA06
set_property -dict {PACKAGE_PIN T16 IOSTANDARD LVDS_25 DIFF_TERM TRUE} [get_ports {rx_data_p[5]}]];# LA07

#---------- LVDS 差分输出 (FPGA -> AD9361) ----------
set_property -dict {PACKAGE_PIN J21 IOSTANDARD LVDS_25} [get_ports fb_clk_p]                      ;# LA08
set_property -dict {PACKAGE_PIN R20 IOSTANDARD LVDS_25} [get_ports tx_frame_p]                    ;# LA09
set_property -dict {PACKAGE_PIN N17 IOSTANDARD LVDS_25} [get_ports {tx_data_p[0]}]                ;# LA11
set_property -dict {PACKAGE_PIN P20 IOSTANDARD LVDS_25} [get_ports {tx_data_p[1]}]                ;# LA12
set_property -dict {PACKAGE_PIN L17 IOSTANDARD LVDS_25} [get_ports {tx_data_p[2]}]                ;# LA13
set_property -dict {PACKAGE_PIN R19 IOSTANDARD LVDS_25} [get_ports {tx_data_p[3]}]                ;# LA10
set_property -dict {PACKAGE_PIN K19 IOSTANDARD LVDS_25} [get_ports {tx_data_p[4]}]                ;# LA14
set_property -dict {PACKAGE_PIN J16 IOSTANDARD LVDS_25} [get_ports {tx_data_p[5]}]                ;# LA15
# 注: 差分对只需约束 P 脚, N 脚由差分原语自动配对

#---------- 单端控制/SPI (LVCMOS25, VCCO=2.5V) ----------
set_property -dict {PACKAGE_PIN J20 IOSTANDARD LVCMOS25} [get_ports enable]                       ;# LA16_P
set_property -dict {PACKAGE_PIN K21 IOSTANDARD LVCMOS25} [get_ports txnrx]                        ;# LA16_N
set_property -dict {PACKAGE_PIN G15 IOSTANDARD LVCMOS25} [get_ports en_agc]                       ;# LA19_P
set_property -dict {PACKAGE_PIN G16 IOSTANDARD LVCMOS25} [get_ports sync_in]                      ;# LA19_N(单卡接地)
set_property -dict {PACKAGE_PIN F18 IOSTANDARD LVCMOS25} [get_ports spi_csn]                      ;# LA26_P
set_property -dict {PACKAGE_PIN E18 IOSTANDARD LVCMOS25} [get_ports spi_clk]                      ;# LA26_N
set_property -dict {PACKAGE_PIN E21 IOSTANDARD LVCMOS25} [get_ports spi_mosi]                     ;# LA27_P
set_property -dict {PACKAGE_PIN D21 IOSTANDARD LVCMOS25} [get_ports spi_miso]                     ;# LA27_N
set_property -dict {PACKAGE_PIN A16 IOSTANDARD LVCMOS25} [get_ports resetb]                       ;# LA28_P
set_property -dict {PACKAGE_PIN A18 IOSTANDARD LVCMOS25} [get_ports {ctrl_in[0]}]                 ;# LA24_P
set_property -dict {PACKAGE_PIN A19 IOSTANDARD LVCMOS25} [get_ports {ctrl_in[1]}]                 ;# LA24_N
set_property -dict {PACKAGE_PIN D22 IOSTANDARD LVCMOS25} [get_ports {ctrl_in[2]}]                 ;# LA25_P
set_property -dict {PACKAGE_PIN C22 IOSTANDARD LVCMOS25} [get_ports {ctrl_in[3]}]                 ;# LA25_N
set_property -dict {PACKAGE_PIN G20 IOSTANDARD LVCMOS25} [get_ports {ctrl_out[0]}]                ;# LA20_P
set_property -dict {PACKAGE_PIN G21 IOSTANDARD LVCMOS25} [get_ports {ctrl_out[1]}]                ;# LA20_N
set_property -dict {PACKAGE_PIN E19 IOSTANDARD LVCMOS25} [get_ports {ctrl_out[2]}]                ;# LA21_P
set_property -dict {PACKAGE_PIN E20 IOSTANDARD LVCMOS25} [get_ports {ctrl_out[3]}]                ;# LA21_N
set_property -dict {PACKAGE_PIN G19 IOSTANDARD LVCMOS25} [get_ports {ctrl_out[4]}]                ;# LA22_P
set_property -dict {PACKAGE_PIN F19 IOSTANDARD LVCMOS25} [get_ports {ctrl_out[5]}]                ;# LA22_N
set_property -dict {PACKAGE_PIN E15 IOSTANDARD LVCMOS25} [get_ports {ctrl_out[6]}]                ;# LA23_P
set_property -dict {PACKAGE_PIN D15 IOSTANDARD LVCMOS25} [get_ports {ctrl_out[7]}]                ;# LA23_N

#---------- I2C / 在位检测 / FMC电源使能 (bank13/33, 3.3V) ----------
set_property -dict {PACKAGE_PIN R7  IOSTANDARD LVCMOS33} [get_ports scl]                          ;# FMC C30
set_property -dict {PACKAGE_PIN U7  IOSTANDARD LVCMOS33} [get_ports sda]                          ;# FMC C31
set_property -dict {PACKAGE_PIN AB14 IOSTANDARD LVCMOS33} [get_ports fmc_prsnt]                   ;# FMC H2, 在位=低
set_property -dict {PACKAGE_PIN Y21 IOSTANDARD LVCMOS33 DRIVE 8} [get_ports fmc_pg_c2m]           ;# FMC D1(R556 0R), 置1=子卡上电

#---------- 时序约束模板 (端口名按顶层实际修改) ----------
# RX: AD9361 DATA_CLK->DATA 延迟 0.25~1.25ns, setup/hold由工具反算
# set_input_delay -clock rx_clk -max 1.25 [get_ports {rx_data_p[*]}]
# set_input_delay -clock rx_clk -min 0.25 [get_ports {rx_data_p[*]}]
# TX: AD9361 端 setup>=1ns, hold>=0ns (相对 FB_CLK)
# set_output_delay -clock tx_clk -max 1.00 [get_ports {tx_data_p[*]}]
# set_output_delay -clock tx_clk -min 0.00 [get_ports {tx_data_p[*]}]

#---------- 备用: 底板100MHz PL时钟 ----------
# set_property -dict {PACKAGE_PIN Y18 IOSTANDARD LVCMOS33} [get_ports clk_100m_p]
```

---

## 5. Vivado 工程架构要点

### 5.1 时钟方案
- **RX 域**：`data_clk_p` (LA00→M19, MRCC) IBUFDS → BUFG → 驱动 IDDR 采样；RX_FRAME 对齐（ADI 用 IODELAY+bitslip）
- **TX 域**：由 DATA_CLK 经 MMCM 派生 TX 时钟；`fb_clk` 用 **ODDR 原语转发** TX 时钟到 LA08（保证与 DATA_CLK 同频同占空比——AD9361 硬性要求）
- 系统其他逻辑可用底板 100MHz (Y18) 或 AD9361 CLK_OUT (L18)
- **强烈建议直接复用 ADI 开源 IP `axi_ad9361`**（github.com/analogdevicesinc/hhdl），以上全部细节（IDDR/ODDR/IODELAY/对齐/MMCM）均已实现并经量产验证

### 5.2 推荐最小系统（PS 侧控制）
```
Zynq PS7 (DDR 1GB, UART, SD/QSPI 启动)
  └─ AXI GP ─┬─ Xilinx AXI SPI (MODE 0, ≤50MHz, CS低有效) ─→ SPI 四线
             ├─ Xilinx AXI GPIO (双通道: enable/txnrx/resetb/en_agc/sync + ctrl_in/out)
             ├─ Xilinx AXI IIC (SCL/SDA R7/U7, 100k/400k, 需上拉*) ─→ AD7291@0x20 / EEPROM@0x50
             └─ axi_ad9361 (ADI) ─→ LVDS 数据口
                └─ axi_dmac (ADI) ─→ PS DDR (IQ 流)
* 子卡I2C上拉未贴: 用FPGA内部上拉(PULLUP属性,~弱)或将AXI IIC开漏+外部2.2k上拉到3.3V
```

### 5.3 工程清单（Vivado 必要信息速查）
| 项 | 值 |
|---|---|
| 器件 | `xc7z020clg484-1`（按丝印速度级） |
| VADJ | J2 → **2.5V**；XDC 差分口 LVDS_25、单端口 LVCMOS25 |
| DDR | MT41K256M16RE-125 ×2，32bit，1066MHz |
| SPI | MODE 0；24bit 帧：6b指令+10b地址+8b数据 |
| LVDS 采样 | IBUFDS(LVDS_25,DIFF_TERM) + IDDR(SAME_EDGE_PIPELINED?) 按 ADI IP |
| TX 时钟转发 | ODDR → fb_clk（同频同占空比） |
| 上电默认 | RESETB 脉冲复位后 SPI 初始化（参考 no-OS `ad9361_setup()`） |

### 5.4 软件路线（按难度递增）
1. **no-OS（裸机）**：github.com/analogdevicesinc/no-OS → `projects/fmcomms2`（fmcomms2/3/4 同一工程）；把官方载板（如 zc702/zedboard）的 XDC 换成本文第 4.4 节即可移植。PS 跑 C，含完整 ad9361.c 驱动（校准/AGC/调谐全有）
2. **Linux + libiio/IIO Oscilloscope**：ADI 内核（github.com/analogdevicesinc/linux，驱动 `ad9361`）+ PetaLinux/Yocto(meta-adi)；`iio_attr/iio_readdev` 直接收发，图形化看频谱
3. PL 逻辑参考：github.com/analogdevicesinc/hhdl（axi_ad9361/axi_dmac/util_adc_pack 等 IP 与参考工程）

---

## 6. 硬件检查清单（接卡前后）

| 步骤 | 操作 | 判据 |
|---|---|---|
| 1 | ⚠ 不接卡，万用表量 FMC VADJ（G39/H40 对 GND）确认跳线 J2 实际档位 | =2.5V（若不是，调 J2） |
| 2 | 固件第一步：PL 驱动 **Y21（fmc_pg_c2m）=1** 给子卡上电（经 R556 0R→FMC D1）；等待 ≥100ms 再操作其余信号 | AD7291 读到 1.8V/1.3V 轨（或 12V 输入电流明显增大）。⚠ **DS21 绿灯由 3.3VAUX 常供、插卡即亮，不能作为主电源判据** |
| 3 | 量子卡 TP（或 I2C 读 AD7291@0x20） | 1.8V/1.3V_A/1.3V_B 正常 |
| 4 | PS 端先跑 GPIO+SPI 裸机：RESETB 脉冲 → SPI 写读回验证（如写状态寄存器后回读） | 读写一致 |
| 5 | I2C 扫描总线 | 0x20(AD7291)、0x50(EEPROM) 应答 |
| 6 | 跑 no-OS ad9361_setup() | PLL 锁定、校准通过，ENSM 进入 FDD/RX |
| 7 | 数据链路 | RX: RX_FRAME/data 有效；TX: 发单音用频谱仪/另一接收机验证 |

> 注意：Y21 是 PL 引脚，**bitstream 加载前子卡完全断电**——这是正常设计（FMC 规范允许载板控制 PG_C2M）。调试时若发现 SPI/I2C 全部无应答，先检查 Y21 是否已拉高（DS21 亮仅说明 3.3VAUX 在位，与主电源无关）。上电默认态：FPGA 未配置时 Y21 弱态，子卡不上电，安全。

**射频安全**：RX 输入绝对最大 **+2.5 dBm 峰值**——严禁接信号源大功率；TX 输出最大约 +8 dBm。

### 6.5 连接正确性分层判定（"怎么确认接对了"）

> 原理：管脚映射已在文档层三路交叉验证（底板FMC页↔连接器网络↔核心板Zynq符号），并复用 ADI ZC702 蓝本；**物理/焊接/配置层面**的正确性用下面五层实测闭环。逐层推进，上层不过不碰下层。

| 层 | 验证什么 | 怎么做（工具） | 通过判据 | 出处 |
|---|---|---|---|---|
| L0 机械 | 卡插对、射频口不接错 | 目检：FMC 防呆唯一接法；SMA 丝印 J110/J111=RX1A/RX2A（输入），J112/J113=TX1A/TX2A（输出） | — | 子卡原理图 §6 |
| L1 静态供电 | 载板三轨电压 | **不接卡**上电，万用表量 FMC 背面：G39/H40(VADJ)=2.5V，C35/C37=12V，C39/D36/D38/D40=3.3V | 三值全部正确 | 底板 P19 + 子卡电源页 |
| L2 上电+I2C | PG_C2M/Y21/R556、三轨带载、I2C 映射 | 接卡，最小 bit（system_top 中 `assign fmc_pg_c2m=1`）→ I2C 扫描 + **AD7291 上电前后对比读电压** | 0x20、0x50 应答；Y21=1 后 AD7291 读回 1.8/1.3A/1.3B（Y21=0 时≈0）；VDD_INTERFACE=2.5V（顺带电学验证 J2 档位）。DS21 仅证在位+3.3VAUX | 子卡原理图 §2/§5 + 笔记 §4.3 |
| L3 控制面 | SPI 四线 + RESETB 映射 | ① SPI 写-读回（写安全寄存器再读回比对）② 反证：RESETB=0 期间读回应失效 ③ 配置后 CLK_OUT(L18) 出现时钟（ILA/示波器）④ 终判据：no-OS `ad9361_setup()` 跑通（内含 PLL 锁定检查） | 写读一致；复位期无响应；L18 有时钟；setup 无报错 | ad9361.pdf §1.5 + no-OS 2021_R2 `projects/ad9361` |
| L4 数据面 | LVDS 16 对映射+时序 | ILA/示波器：data_clk(M19/M20) 频率=**4×fs**（如 25MSPS→100MHz）；rx_frame(N19/N20) 有帧波形；rx_data 无输入时为接近 0 的小幅噪声码字、I/Q 交替 | 三者齐全，码值合理 | 笔记 §4.1 + 勘误(DATA_CLK=4×fs) |
| L5 端到端 | 全链路（金标准） | **一根 SMA 线自环 TX1A(J112)→RX1A(J110)**：no-OS 设 TX 发单音，RX 抓数（DMA→DDR→串口/网口传 PC）做 FFT | FFT 上同频单音清晰（约 ±0 偏移）；换 TX2A→RX2A 复验通道 2 | 子卡原理图 §4 RF 前端 |

**诊断速查表**（哪层失败 → 先查什么）：

| 现象 | 最可能原因（按概率排序） |
|---|---|
| AD7291 读不到 1.8V/1.3V（主电未上） | Y21 未拉高(bit 里漏)→R556 不通→12V 未到 C35/C37→ADP2164 使能链异常 |
| DS21 不亮（罕见：插卡即应亮） | 卡未插到位→载板 3P3V/3P3VAUX 未到 D32/C39 |
| I2C 无应答 | 总线无上拉（子卡 R211/R212 DNI，需载板/FPGA 内部上拉）→SCL/SDA 映射。（AD7291/EEPROM 由 3.3VAUX 供电，主电未上也应应答） |
| SPI 读回全 0x00 | 卡未上电→MISO(D21) 线不通→CS 未拉低 |
| SPI 读回全 0xFF | MOSI(E21) 或 CLK(E18) 不通→SPI 模式非 Mode0→RESETB 被持有 |
| 写读回偶对偶错 | SPI 时钟过快/线太长（降速试）→电平（VADJ 档位） |
| ad9361_setup PLL 不锁 | SPI 间歇错误→40MHz 晶振未起振/DCXO 未校准→寄存器序列与版本不匹配 |
| data_clk 无时钟 | BB PLL 未配好（回 L3）→LA00 对线问题（低概率） |
| 时钟有但数据乱码/误码 | LVDS 对序或极性反→IDDR 延时/bitslip 未收敛→set_input_delay 约束缺失 |
| 自环收不到单音 | ENSM 未进 FDD/TX 态(TXNRX/ENABLE)→LO/增益/衰减设置→衰减过大（TX 衰减 90dB 默认值未改） |

工具清单：万用表、Vivado ILA、一根 SMA 射频线、no-OS 2021_R2（`projects/ad9361`）；示波器可选（ILA 可替代大部分场景）。

---

## 7. 遗留不确定项（实测确认）
1. MLK 底板 VADJ 出厂默认档位（文档未写）——实测
2. ~~PG_C2M 是否 NC~~ **已核实**：底板 P19 原理图 + 实板确认，PG_C2M 经 R556（0Ω 跳线，实板已贴、R555 未贴）→ Zynq Y21。固件拉高 Y21 即上电
3. AD7291 精确 I2C 地址偏移（AS0/AS1 接法，原理图密集难辨）—— I2C 扫描确认（0x20~0x2F 范围）
4. 米联客原理图个别 CEP 引脚 P/N 归属（不影响 FMC）
5. AD9361 采样率上限精确值以 UG-570 为准（约 61.44 MSPS）
6. R556 实际阻值（丝印标 0Ω）——欧姆表确认导通即可（见第 6 节检查清单）

## 8. 参考资料
- AD9361 Data Sheet Rev.G（本地 `ad9361.pdf`）；**UG-570** AD9361 User Guide（寄存器/校准细节，建议下载）
- AD-FMCOMMS3-EBZ 原理图（本地解压 `unzipped/`）
- ADI Wiki: <https://wiki.analog.com/resources/eval/user-guides/ad-fmcomms3-ebz>（硬件/软件指南）
- ADI no-OS: <https://github.com/analogdevicesinc/no-OS>
- ADI HDL(hhdl): <https://github.com/analogdevicesinc/hhdl>
- ADI Linux: <https://github.com/analogdevicesinc/linux>、libiio: <https://github.com/analogdevicesinc/libiio>
- VITA 57.1 FMC 标准（PG_C2M 时序定义）；fmchub VITA57 引脚表: <https://fmchub.github.io/appendix/VITA57_FMC_HPC_LPC_SIGNALS_AND_PINOUT.html>
- 米联客 V22 资料目录（本地 `/mnt/c/Users/me/seme5/SDR/V22/`）
