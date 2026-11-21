# MLK-L1-7020 (Zynq-7020) + AD-FMCOMMS3-EBZ (AD9361) SDR 收发机总体架构设计

> 版本：v1.0（2026-10-22）
> 本文是整个项目的**顶层设计文档**，回答三个问题：系统长什么样（架构）、Vivado 工程怎么做（阶段一）、软件路线怎么走（阶段二裸机 no-OS → 阶段三 Linux）。
>
> **配套文档（先读）**：
> - 《FMCOMMS3_AD9361_与_MLK-L1-7020_Vivado集成笔记.md》——引脚映射与 XDC（本文直接引用，不重复）
> - 《zynq板卡资源.md》《zynq板卡基础使用.md》——板卡外设与启动方式
> - `V22/03_soc_demo/3-2_ex_soc_sdk/01_start_soc/soc_prj/uisrc/06_doc/7015FA.tcl`——米联客官方 PS7 配置预设（本文 PS 配置的权威基准）
>
> **本文所有关键事实均经在线核实**（ADI hdl/no-OS/linux 仓库，2026-10 查证），核实来源见第 12 节。标注 ⚠ 的为需实测确认项。

---

## 1. 设计目标与系统指标

### 1.1 项目目标
在米联客 MLK-L1-CZ06-7020（XC7Z020CLG484-1）+ AD-FMCOMMS3-EBZ（AD9361，FMC-LPC 子卡）上构建一套完整 SDR 收发机：

1. **PL（FPGA）**：AD9361 LVDS 数据接口、IQ 数据打包/解包、DMA 搬运到 DDR；
2. **PS（ARM 裸机）**：AD9361 全套初始化/校准/调谐控制，完成回环收发验证（no-OS）；
3. **PS（Linux）**：IIO 子系统 + libiio，标准 SDR 软件生态（iiod / IIO Oscilloscope / 自研应用）；
4. **演进能力**：数据路径中预留自定义 DSP（DDC/DUC/滤波/帧处理）的插入点。

### 1.2 系统指标（由 AD9361 与板卡决定）

| 指标 | 数值 | 备注 |
|---|---|---|
| 频率范围 | RX 70 MHz ~ 6 GHz / TX 46.875 MHz ~ 6 GHz | LO 步进 2.4 Hz |
| 通道 | 2T2R（可配 1T1R） | FMCOMMS3 只引出 RX1A/RX2A/TX1A/TX2A |
| 信号带宽 | 200 kHz ~ 56 MHz | 片内 FIR/抽取插值可配 |
| 采样率 | ~615 kSPS ~ 61.44 MSPS | LVDS 模式上限 |
| 数据位宽 | ADC/DAC 12 bit，PL 内对齐为 16 bit | 4 路（I0/Q0/I1/Q1）×16 bit 打包 64 bit |
| DMA 吞吐 | RX/TX 各 ≤ 61.44M × 8 byte(4ch×16b) ≈ 492 MB/s 峰值 | 经 AXI HP 口到 DDR3L，远低于 1066 MT/s×4B 带宽 |
| 控制接口 | SPI（≤50 MHz，Mode 0）+ GPIO + I2C 监控 | 见第 4 节 |
| 射频安全 | RX 输入绝对最大 **+2.5 dBm 峰值**；TX 最大约 +8 dBm | 严禁大功率灌入 |

### 1.3 关键决策：全面复用 ADI 开源生态

**决策：不自研 LVDS 接口与 DMA，直接移植 ADI 官方 HDL 参考设计（fmcomms2 工程，hdl_2021_r2 分支）到 MLK 载板。**

理由：
1. AD9361 LVDS 接口的 IDDR/ODDR/IODELAY/bitslip/帧对齐细节多、调试不可见，ADI IP（`axi_ad9361`）经量产验证；
2. **ZC702 载板与 MLK 板同为 `xc7z020clg484-1`**，ADI 官方支持 ZC702，移植面最小（仅换引脚约束 + PS 配置 + 裁剪无关外设）；
3. `axi_ad9361` + `axi_dmac` 的寄存器布局被 no-OS 驱动和 Linux 驱动（`cf_axi_adc` / `axi-dmac`）硬性依赖，自研 IP 意味着三层软件全部重写；
4. 学习价值不受损：数据路径每个环节（wfifo/cpack/upack/dmac）都是可读源码，自定义 DSP 仍可在标准框架内插入。

代价与取舍：接受 ADI 框架的构建方式（Tcl 生成 Block Design，非手工 GUI 搭建）。

### 1.4 版本配对矩阵（重要，先固定再开工）

| 组件 | 版本/分支 | 说明 |
|---|---|---|
| Vivado / Vitis | **2021.2** | 用户已选定；WebPACK 免费授权覆盖 xc7z020 |
| ADI HDL | 分支 **`hdl_2021_r2`** | 官方 Release Notes 明确支持 Vivado 2021.2；`projects/fmcomms2/zc702` 已核实存在，工程结构与 2022 线同构 |
| ADI no-OS | 分支 **`2021_R2`** | 工程 `projects/ad9361`（已核实该分支同样为 ad9361 命名，builds.json/src 结构同 2022 线） |
| ADI Linux | 分支 **`2021_R2`** | hdl 2021_R2 Release Notes 官方指定配套；`arch/arm/boot/dts/zynq-zc702-adv7511-ad9361-fmcomms2-3.dts` 已核实存在，绑定与 2022/2023 线完全一致（adi,axi-ad9361-6.00.a / IRQ 57,56 / GPIO 98~102） |
| PetaLinux | **2021.2** | 宿主须 Ubuntu 20.04（WSL2 或物理机/虚拟机） |
| libiio / IIO Oscilloscope | 随 ADI 内核配套 / PC 端最新 | Oscilloscope 建议装在 PC 上走网络后端 |

> 备选：若日后升到 Vivado 2022.2，五件套整体切换为 hdl `hdl_2022_r2` + no-OS `2022_R2` + Linux `2023_R2` + PetaLinux 2022.2（三者已核实同构存在）。
>
> 原则：**五件套版本互相锁定，不单独升级**。ADI 每年发版，越新的分支对 7 系列支持越弱（新版 nhdl/hhdl 已转向 UltraScale+），老分支社区支持有限但稳定够用。

---

## 2. 系统总体架构

### 2.1 顶层框图

```
                 ┌────────────────────────────────────────────────────────────────────┐
                 │                        XC7Z020 CLG484 (PL)                        │
                 │                                                                    │
 ┌──────────┐    │  ┌─────────────┐  l_clk    ┌─────────┐  div_clk  ┌────────────┐   │
 │          │ LVDS│  │             │ 4ch×16b  │util_wfifo│  64bit   │util_cpack2 │   │    ┌─────────────┐
 │ AD9361   │────┼─▶│ axi_ad9361  ├─────────▶│(跨钟域FIFO)├────────▶│ (4ch打包)   ├───┼───▶│ axi_dmac #1 │   │
 │(FMCOMMS3)│    │  │  (PHY+DDS)  │          └─────────┘          └────────────┘   │   │  RX dev2mem │   │
 │          │    │  │             │                                   │fifo_wr     │   └──────┬──────┘   │
 │ DATA_CLK─┼───▶│  │ IDDR/ODDR   │◀──────────── l_clk ◀── util_clkdiv(÷4/÷2)◀────┤          │HP1       │
 │ FB_CLK ◀─┼────┤  │ IODELAY     │          ┌─────────┐          ┌────────────┐   │    ┌─────────────┐   │
 │ TX_D[5:0]│◀───┤  │ bitslip对齐 │  4ch×16b  │util_rfifo│  64bit   │util_upack2 │   │    │ axi_dmac #2 │   │
 │          │    │  │             │◀─────────│(跨钟域FIFO)│◀────────│ (64b解包4ch)│◀──┼────│ TX mem2dev  │   │
 │ SPI ◀────┼────┤  │  TX: DAC+DDS│          └─────────┘          └────────────┘   │    │ (cyclic)    │   │
 │ GPIO◀────┼────┤  └──────┬──────┘                                                  └──────┬──────┘   │
 │ I2C ◀────┼────┤         │AXI-Lite 0x7902_0000/4000                    IRQ(13/12)      │HP2       │
 └──────────┘    │  ┌──────┴──────────────────────────────────────────────────────┐    │          │
                 │  │              AXI 互联 (M_AXI_GP0 控制面 / S_AXI_HP 数据面)    │────┴──────────┤
                 │  └──────────────────────────────────────────────────────────────┘               │
                 └───────────────────────────────┬────────────────────────────────────────────────┘
                                                 │ EMIO / DDR / 中断
                 ┌───────────────────────────────▼────────────────────────────────────────────────┐
                 │                        XC7Z020 (PS, 双核 Cortex-A9)                           │
                 │  SPI0(EMIO)→AD9361寄存器  GPIO(EMIO 64bit)→ENSM/TXNRX/RESETB/AGC/SYNC/CTRL     │
                 │  AXI-IIC(PL)→AD7291/EEPROM  UART1(MIO48/49)控制台  ENET0(RGMII) 千兆网口       │
                 │  DDR3L 1GB(32bit,1066)  SD0 启动  QSPI 固化  USB0                              │
                 │  阶段二：no-OS 裸机应用    阶段三：PetaLinux + IIO + libiio + iiod               │
                 └────────────────────────────────────────────────────────────────────────────────┘
```

架构上分为**三个平面**，三者物理通道独立、互不抢占：

| 平面 | 通道 | 内容 |
|---|---|---|
| **数据面** | LVDS 6+6 对 → `axi_ad9361` → FIFO/打包 → `axi_dmac` → AXI HP1/HP2 → DDR | IQ 采样流，全硬件，PS 只配置描述符 |
| **控制面** | PS SPI0（EMIO 出 PL）→ AD9361 SPI；PS GPIO（EMIO）→ ENABLE/TXNRX/RESETB/EN_AGC/SYNC/CTRL_IN，CTRL_OUT 回读 | 寄存器读写、ENSM 状态机、实时增益 |
| **监测面** | PL 内 AXI IIC → FMC SCL/SDA → AD7291（电压/温度）、M24C02 EEPROM | 板级监控、板卡识别 |

### 2.2 数据通路（微架构）

**RX（接收）链**，自 AD9361 到 DDR：

| 级 | 模块 | 时钟域 | 功能 |
|---|---|---|---|
| 1 | `axi_ad9361` PHY | `l_clk` (=DATA_CLK) | IBUFDS+IDDR 采 6 对 LVDS DDR；IODELAY+bitslip 对齐 RX_FRAME；串并转换恢复 12bit 样本→16bit 对齐 |
| 2 | `util_wfifo` (4ch×16b) | `l_clk` → `div_clk` | 跨时钟域 FIFO（l_clk 4×fs → div_clk fs），带溢出上报 |
| 3 | `util_cpack2` | `div_clk` | 4 通道×16bit 打包为 64bit 流（I0,Q0,I1,Q1 各占 16b） |
| 4 | `axi_dmac`（RX，dev2mem，非循环） | `div_clk`→AXI | 流式写入 DDR 描述符缓冲区；中断通知 PS |
| 5 | PS DDR3L 经 **S_AXI_HP1** | — | 64bit HP 口，专用数据面 |

**TX（发送）链**，自 DDR 到 AD9361（与 RX 完全对称）：

| 级 | 模块 | 功能 |
|---|---|---|
| 1 | DDR → `axi_dmac`（TX，mem2dev，**cyclic=1 循环回放**）经 **S_AXI_HP2** | 一段 IQ 波形循环发射 |
| 2 | `util_upack2` | 64bit 流解包为 4ch×16bit |
| 3 | `util_rfifo` | `div_clk` → `l_clk` 跨钟域，下溢上报 |
| 4 | `axi_ad9361` DAC 通道（内含 **DDS**：TX 可不经过 DMA，由片内 CORDIC DDS 直接产生单音/双音，用于最初的本振/频谱验证） | ODDR+LVDS 发送，FB_CLK 由 ODDR 转发 |

**通道格式约定**（no-OS 与 Linux 完全一致）：
- 采样数据 16bit 二进制补码（高 4 bit 为 12bit ADC 值的符号扩展）；
- 通道顺序：`ch0=RX1-I, ch1=RX1-Q, ch2=RX2-I, ch3=RX2-Q`（TX 同理）；
- DMA 缓冲区为 64bit 对齐的交错样本：`I0 Q0 I1 Q1 I0 Q0 I1 Q1 ...`

### 2.3 控制通路

| 接口 | 实现机制 | 资源占用 | 说明 |
|---|---|---|---|
| AD9361 SPI | **PS SPI0 控制器经 EMIO 出 PL**，经 IOBUF 到 FMC LA26/27（E18/E21/D21/F18，LVCMOS25） | 无 PL 逻辑开销 | 裸机与 Linux 都用标准 SPI 驱动（Linux 绑定见 10.3）；帧格式 24bit=6b指令+10b地址+8b数据，Mode 0 |
| ENSM/GPIO | **PS GPIO 经 EMIO**（64bit），`system_top` 用 `ad_iobuf` 缓冲到 FMC | 见下表 | 软件按 gpio 编号操作（sysfs/libgpiod/裸机 EMIO 寄存器） |
| 监测 I2C | **Xilinx AXI IIC IP**（PL，0x4160_0000）→ FMC SCL/SDA（R7/U7，bank13，3.3V） | 1 个 AXI 外设 | 子卡上拉电阻 DNI 未贴，⚠ 载板上拉情况需实测，必要时 XDC 加 PULLUP 或飞线 2.2kΩ |

**GPIO EMIO 映射表**（Zynq-7000 的 gpio0 编号 = MIO 0~53，EMIO 从 54 起；与 ADI 官方表一致）：

| AD9361 信号 | 方向(FPGA 视角) | EMIO 索引 | gpio0 编号 | Linux DT 引用 |
|---|---|---|---|---|
| EN_AGC | out | 44 | 98 | `en_agc-gpios = <&gpio0 98 0>` |
| SYNC_IN | out | 45 | 99 | `sync-gpios` |
| RESETB | out | 46 | 100 | `reset-gpios` |
| ENABLE | out | 47 | 101 | `enable-gpios` |
| TXNRX | out | 48 | 102 | `txnrx-gpios` |
| CTRL_IN[3:0]（ctl） | out | 43:40 | 97:94 | —（驱动内部使用） |
| CTRL_OUT[7:0]（status） | in | 39:32 | 93:86 | —（状态回读） |

> 单卡使用：SYNC_IN 软件常置低；ENABLE/TXNRX 由 AD9361 驱动的状态机（ENSM）API 控制，FDD 模式下无需实时翻转。

### 2.4 时钟架构

```
底板 33.333MHz ─▶ PS PLL ─┬─ APU 666.67MHz（CPU 6:2:1）
                          ├─ DDR PLL 1066.67 → DDR3L 533.33MHz(1066 MT/s, 32bit)
                          └─ IO PLL 1000MHz ─┬─ FCLK0 = 100MHz  (sys_cpu_clk: AXI-Lite/控制域、DMA 寄存器域)
                                             └─ FCLK1 = 200MHz (sys_dma_clk: HP 互连、IODELAY 参考时钟 REFCLK)

FMCOMMS3 板载 40MHz 晶体 ─▶ AD9361 DCXO/BB PLL ─┬─ DATA_CLK(=l_clk) ─▶ PL(M19, MRCC) LVDS 接口时钟域
                                                ├─ RX_FRAME/RX_D[5:0] (与 DATA_CLK 同步)
                                                └─ FB_CLK ◀─ PL ODDR 转发（同频同占空比，硬性要求）

PL 内部： l_clk ── util_clkdiv ──▶ div_clk = 采样率 fs
          2R2T 模式 ÷4（DATA_CLK=4×fs），1R1T 模式 ÷2（DATA_CLK=2×fs）
```

**⚠ 重要勘误（修正《集成笔记》§1.2 表述）**：LVDS 双通道（2R2T）模式下 **DATA_CLK = 4 × 采样率**（I/Q 双通道共 48bit/采样组，6 对 DDR 每周期传 12bit，需 4 周期），1R1T 模式 DATA_CLK = 2 × fs。上限核对：DATA_CLK ≤ 245.76 MHz → fs ≤ 61.44 MSPS ✓（UG-570 Figure 79）。例：fs=25 MSPS 时 DATA_CLK=100 MHz。设计中 `l_clk` 域跑 4×fs、`div_clk` 域跑 fs，全部数据处理（pack/fifo/DMA 流接口）在 `div_clk`。

时钟资源要点：
- `rx_clk_in`（DATA_CLK）必须落在**时钟 capable 引脚**：M19 = B34_L13 **MRCC** ✓（引脚映射已保证）；
- FB_CLK（J21/J22）由 `axi_ad9361` 内 ODDR 转发，满足"与 DATA_CLK 同频同占空比"；
- 底板 PL 100MHz（Y18）本设计**不使用**（备用资源，可作自定义 DSP 主时钟）；
- 时序约束模板：`create_clock -period 4`（按 250 MHz 上限约束，与 ADI 官方一致）+ 集成笔记 §4.4 的 set_input/output_delay。

### 2.5 地址映射与中断映射

**AXI 地址映射（沿用 ADI zc702 基址，MLK 不变）**：

| 实例 | 地址 | 挂接 | 说明 |
|---|---|---|---|
| `axi_ad9361`（ADC core） | `0x7902_0000` | GP0 | PHY 状态/延迟校准/PN 校验/ADC 通道 |
| `axi_ad9361`（DAC DDS core） | `0x7902_4000` | GP0 | TX DDS（频率/相位/幅度）、DAC 通道（Linux DT 中拆为两个节点） |
| `axi_ad9361_adc_dma` | `0x7C40_0000` | GP0 | RX DMA |
| `axi_ad9361_dac_dma` | `0x7C42_0000` | GP0 | TX DMA |
| `axi_iic_main` | `0x4160_0000` | GP0 | FMC I2C |
| `axi_sysid_0` | `0x4500_0000` | GP0 | 系统 ID（软件校验 bit 与软件版本匹配，**保留勿删**） |

**中断映射**（xlconcat 16 路 → `IRQ_F2P[15:0]` → GIC。换算公式：`IRQ_F2P[i]`，i=0..7 → GIC ID 61..68 → DT `interrupts=<0 ID-32 ...>`；i=8..15 → GIC ID 84..91）：

| 中断源 | concat 输入 | IRQ_F2P | GIC ID | DT SPI 号 |
|---|---|---|---|---|
| RX DMA (`axi_ad9361_adc_dma/irq`) | In13 | [13] | 89 | **57** |
| TX DMA (`axi_ad9361_dac_dma/irq`) | In12 | [12] | 88 | **56** |
| AXI IIC | In14 | [14] | 90 | 58（自定义，可调整） |

### 2.6 上电与复位时序（MLK 特有，务必写进软件第一步）

```
DC 上电 → PS 启动(FSBL) → 加载 bitstream
   └─▶ 【MLK 特有】bitstream 加载完成瞬间，PL 把 Y21(fmc_pg_c2m) 驱动为高
        └─▶ 子卡电源使能链导通：PG_C2M → ADP2164 → 1.8V → LDO → 1.3V_A/B
             └─▶ 等待 ≥100ms（电源+40MHz 晶体起振）
                  └─▶ 软件：RESETB 低脉冲(≥10ns, 建议1ms) → 拉高
                       └─▶ SPI 初始化序列（ad9361_setup()）：接口模式→BB PLL→RF PLL→FIR/增益表→ENSM 推进→校准
                            └─▶ FDD 收发（DATA_CLK 活跃，PL 数据链路自动锁定）
```

实现方式（二选一，推荐 A）：
- **A（推荐）**：`system_top.v` 中 `assign fmc_pg_c2m = 1'b1;`——bit 加载即上电，无需软件干预；加载前 Y21 无驱动、子卡断电，天然安全；
- B：Y21 接 PS GPIO EMIO（如 EMIO 54 → gpio0 108），由软件控制上电时刻与延时（便于做电源时序实验，需在 XDC/BD 中增配）。

### 2.7 资源预算（xc7z020：53.2k LUT / 106.4k FF / 140 BRAM(36k) / 220 DSP）

裁剪 HDMI/SPDIF 后的 fmcomms2 参考设计（Zedboard 同器件官方支持，可完整放下）：

| 资源 | 估算占用 | 占比 | 备注 |
|---|---|---|---|
| LUT | 9k ~ 13k | ~20% | 主体：axi_ad9361 PHY + DDS(CORDIC) + DMAC×2 |
| FF | 12k ~ 16k | ~14% | |
| BRAM36 | 30 ~ 40 | ~25% | wfifo/rfifo + dmac 内部 FIFO + sysid |
| DSP | ≈0 | — | DDS 选 CORDIC（LUT 实现）；自定义 DSP 时再引入 |

**结论**：余量 >70%，为阶段四自定义 DSP（DDC/DUC/滤波器组）预留充足。

### 2.8 物理连接清单：FMC 一条通道全部搞定（无需任何额外数字连接）

AD-FMCOMMS3-EBZ 是**纯 FMC 子卡**，与载板之间的全部电气交互都走 FMC LPC 连接器（J19）：

| 需求 | 承载方式 | 结论 |
|---|---|---|
| 供电（1.3V/1.8V 生成、GPO 3.3V） | FMC **12V0**（主输入→子卡 Buck/LDO 自产 1.8/1.3V）+ **3P3V** + **VADJ**（数字 IO 电平） | ✅ FMC 电源引脚 |
| 时钟参考 | 子卡**板载 40MHz 晶体** + AD9361 DCXO 自校准；FPGA 侧用 AD9361 送回的 DATA_CLK | ✅ 无需外部时钟/载板时钟 |
| 数据口 | 16 对 LVDS + FB_CLK 全在 FMC LA00~LA15 | ✅ FMC 信号引脚 |
| 控制（SPI/GPIO/ENSM） | FMC LA16~LA28 | ✅ FMC 信号引脚 |
| 监测 I2C（AD7291/EEPROM） | FMC SCL/SDA（C30/C31） | ✅ FMC 信号引脚 |
| 子卡上电使能 | **PG_C2M = FMC D1 引脚**（经 Y21 驱动，见 §2.6） | ✅ FMC 信号引脚 |
| 在位检测 | PRSNT_M2C_L = FMC H2 | ✅ FMC 信号引脚 |

FMC 之外**唯一**要接的是射频口（这不是数字连接）：RX1A/RX2A 输入（J110/J111）、TX1A/TX2A 输出（J112/J113）接天线/信号源/频谱仪，注意 RX 绝对最大 +2.5 dBm。

无需使用的预留：J105 外参考时钟输入（默认 C113 不贴，除非要外注入参考）、SYNC_IN 多卡同步（单卡由 GPIO 置低）。两个"非线缆"前提：底板 J2 跳线 VADJ=**2.5V**；子卡 I2C 上拉未贴（可能需弱上拉/飞线，仅影响监测面，见 §8 风险 #2）。

---

## 3. 分阶段路线图

```
阶段0 硬件确认 ──▶ 阶段1 Vivado 移植 ──▶ 阶段2 裸机 no-OS ──▶ 阶段3 Linux ──▶ 阶段4 扩展
(半天~1天)        (3~7天,一次通关)      (1~2周)              (1~2周)          (按需)
 量VADJ/检查J2      载板四件套移植          SPI点亮→ad9361_setup  PetaLinux工程     自定义DSP插入
 I2C上拉确认        PS配置=7015FA+增量      校准→DDS单音验证      ADI内核+DTS       TDD/多板同步
                   生成bit+XSA            DMA环回+采集          libiio/iiod       性能优化
                                          (可选TINYIIOD)
```

每阶段的**出口判据**（全部满足才进入下一阶段）：

| 阶段 | 出口判据 |
|---|---|
| 0 | FMC VADJ 实测 = 2.5V；接卡后子卡 DS21 亮（bit 加载后）；I2C 总线扫描到 0x20/0x50 |
| 1 | Vivado 实现 0 时序违例；生成 bit + XSA；JTAG 下载后 UART 能跑 hello（借用米联客 SDK 例程验证 PS 配置） |
| 2 | no-OS 控制台起；PLL 锁定+校准通过；DDS 单音经频谱仪/接收机验证；DMA 采集数据 IQ 正交性/幅度合理 |
| 3 | Linux 起，网口通；`iio_info` 列出 cf-ad9361-lpc 两核；`iio_readdev` 采集；PC 端 Oscilloscope 看到频谱 |
| 4 | 自定义 DSP 上线，指标验证 |

---

## 4. 阶段一：Vivado 工程（ADI HDL 载板移植）

### 4.1 构建环境

推荐**全 WSL2 方案**（一套环境跑完 Vivado/Vitis/PetaLinux；ADI 官方构建脚本明确支持 Linux/Cygwin/WSL）：
- WSL2 Ubuntu 20.04 + Vivado/Vitis 2021.2 Linux 版（WebPACK 免费授权）+ X 补丁；
- JTAG 下载两个办法：`usbipd-win` 把 JTAG USB 透传进 WSL；或仅在 Windows 侧装 Vivado Hardware Manager 烧写 `.bit`/`BOOT.bin`（文件跨平台通用）。
- 备选：Windows 版 Vivado 2021.2 + Cygwin make（ADI 支持），PetaLinux 则必须 Linux。

```bash
# 环境（WSL2）
sudo apt install git make build-essential
git clone -b hdl_2021_r2 https://github.com/analogdevicesinc/hdl.git
export PATH=/tools/Xilinx/Vivado/2021.2/bin:$PATH
```

### 4.2 载板移植：新建 `projects/fmcomms2/mlkl17020/`

ADI 工程结构是"**公共 Block Design + 载板差异**"两层：`projects/fmcomms2/common/fmcomms2_bd.tcl`（数据通路，载板无关，**不改**）+ `projects/fmcomms2/<carrier>/`（四件套）。以 `zc702/` 为模板复制为 `mlkl17020/`，修改以下四个文件：

```
hdl/projects/fmcomms2/mlkl17020/
├── Makefile           # 载板依赖清单（去 HDMI/SPDIF/pmod）
├── system_top.v       # 顶层端口（裁剪+新增 MLK 特有引脚）
├── system_constr.xdc  # 引脚约束（换成集成笔记 §4.4 的 MLK 引脚）
└── system_bd.tcl      # PS 配置（7015FA 预设 + ADI 增量）
```

#### 4.2.1 `system_top.v`（相对 zc702 模板的增删）

| 操作 | 端口 | 原因 |
|---|---|---|
| **删** | `gpio_bd[11:0]`、`hdmi_*`、`spdif`、`spi_udc_*`、`gpio_muxout_tx/rx` | PMOD/HDMI/SPDIF 为 zc702 演示外设；muxout 是 FMCOMMS2 外部 LO 的 PLL 锁定指示，FMCOMMS3 无此电路 |
| **留** | DDR/fixed_io 全套、`rx_clk_in_p/n`、`rx_frame_in_p/n`、`rx_data_in_p/n[5:0]`、`tx_clk_out_p/n`、`tx_frame_out_p/n`、`tx_data_out_p/n[5:0]`、`enable`、`txnrx`、`gpio_resetb/sync/en_agc`、`gpio_ctl[3:0]`、`gpio_status[7:0]`、`spi_csn/clk/mosi/miso`、`iic_scl/sda`、`tdd_sync_*` | 与 AD9361/FMC 一一对应 |
| **增** | `output fmc_pg_c2m`、`input fmc_prsnt` | **MLK 特有**：Y21 子卡电源使能（§2.6 方案 A 直接 `assign fmc_pg_c2m=1'b1`）；AB14 在位检测（可只约束不使用） |

模板其余部分（`ad_iobuf` 例化、SPI EMIO 缓冲、TDD 端口穿接）原样保留。

#### 4.2.2 `system_constr.xdc`

把集成笔记 §4.4 的引脚表**按 ADI 端口命名重写**（端口名必须与 system_top 一致）。对照关系（其余信号同理，逐条对应）：

```tcl
# LVDS 数据口（LVDS_25，引脚取自集成笔记 §4.1，已与 zc702 模板格式对齐）
set_property -dict {PACKAGE_PIN M19 IOSTANDARD LVDS_25 DIFF_TERM TRUE} [get_ports rx_clk_in_p]
set_property -dict {PACKAGE_PIN N19 IOSTANDARD LVDS_25 DIFF_TERM TRUE} [get_ports rx_frame_in_p]
set_property -dict {PACKAGE_PIN P17 IOSTANDARD LVDS_25 DIFF_TERM TRUE} [get_ports {rx_data_in_p[0]}]
# ... rx_data_in_p[1..5] = N22/M21/J18/L21/T16
set_property -dict {PACKAGE_PIN J21 IOSTANDARD LVDS_25} [get_ports tx_clk_out_p]   ;# FB_CLK
set_property -dict {PACKAGE_PIN R20 IOSTANDARD LVDS_25} [get_ports tx_frame_out_p]
# ... tx_data_out_p[0..5] = N17/P20/L17/R19/K19/J16

# 单端控制/SPI（LVCMOS25，引脚取自集成笔记 §4.2）
set_property -dict {PACKAGE_PIN J20 IOSTANDARD LVCMOS25} [get_ports enable]
set_property -dict {PACKAGE_PIN K21 IOSTANDARD LVCMOS25} [get_ports txnrx]
set_property -dict {PACKAGE_PIN G15 IOSTANDARD LVCMOS25} [get_ports gpio_en_agc]
set_property -dict {PACKAGE_PIN G16 IOSTANDARD LVCMOS25} [get_ports gpio_sync]
set_property -dict {PACKAGE_PIN F18 IOSTANDARD LVCMOS25 PULLTYPE PULLUP} [get_ports spi_csn]
set_property -dict {PACKAGE_PIN E18 IOSTANDARD LVCMOS25} [get_ports spi_clk]
set_property -dict {PACKAGE_PIN E21 IOSTANDARD LVCMOS25} [get_ports spi_mosi]
set_property -dict {PACKAGE_PIN D21 IOSTANDARD LVCMOS25} [get_ports spi_miso]
set_property -dict {PACKAGE_PIN A16 IOSTANDARD LVCMOS25} [get_ports gpio_resetb]
# gpio_ctl[0..3]   = A18/A19/D22/C22
# gpio_status[0..7]= G20/G21/E19/E20/G19/F19/E15/D15

# I2C / 在位 / 子卡电源使能（bank13/33，3.3V）
set_property -dict {PACKAGE_PIN R7  IOSTANDARD LVCMOS33} [get_ports iic_scl]
set_property -dict {PACKAGE_PIN U7  IOSTANDARD LVCMOS33} [get_ports iic_sda]
set_property -dict {PACKAGE_PIN AB14 IOSTANDARD LVCMOS33} [get_ports fmc_prsnt]
set_property -dict {PACKAGE_PIN Y21 IOSTANDARD LVCMOS33 DRIVE 8} [get_ports fmc_pg_c2m]

# 时钟（按 250MHz 上限约束，与 ADI 官方一致；LVDS 时序约束见集成笔记 §4.4 末尾）
create_clock -name rx_clk -period 4.000 [get_ports rx_clk_in_p]

# bit 属性（沿用米联客固化经验，见《zynq板卡基础使用.md》）
set_property CFGBVS VCCO [current_design]
set_property CONFIG_VOLTAGE 3.3 [current_design]
set_property BITSTREAM.GENERAL.COMPRESS true [current_design]
```

> 注意两点：① 子卡把 FMC D20(LA17_P)/C23(LA18_N) 接到了电源轨，对应 Zynq B19/C20 **不约束不用**（ADI 官方做法）；② 差分对只约束 P 脚。

#### 4.2.3 `system_bd.tcl`——PS 配置（**本文核心增量**）

zc702 模板用 `PCW_IMPORT_BOARD_PRESET ZC702` 加载 Xilinx 官方预设，MLK 无官方预设。**以米联客 `7015FA.tcl`（权威、含 DDR 写均衡/读写门/数据眼训练等校准参数与完整 MIO 树）为基础，叠加 ADI 数据面所需增量**。

做法：把 `7015FA.tcl` 复制为本载板 `mlk7020_preset.tcl`，在 `system_bd.tcl` 中先应用预设再打增量补丁（或直接在 GUI 配好后导出 XPS 格式 tcl 回填）。增量参数清单（其余全按预设）：

```tcl
# ---- 在 7015FA 预设基础上叠加的 ADI 数据面增量 ----
# 时钟输出给 PL
ad_ip_parameter sys_ps7 CONFIG.PCW_EN_CLK0_PORT 1
ad_ip_parameter sys_ps7 CONFIG.PCW_EN_RST0_PORT 1
ad_ip_parameter sys_ps7 CONFIG.PCW_FPGA0_PERIPHERAL_FREQMHZ 100.0   ;# sys_cpu_clk
ad_ip_parameter sys_ps7 CONFIG.PCW_EN_CLK1_PORT 1
ad_ip_parameter sys_ps7 CONFIG.PCW_EN_RST1_PORT 1
ad_ip_parameter sys_ps7 CONFIG.PCW_FPGA1_PERIPHERAL_FREQMHZ 200.0   ;# sys_dma_clk + IODELAY REFCLK
# AXI：控制面 GP0 + 数据面 HP 口
ad_ip_parameter sys_ps7 CONFIG.PCW_USE_M_AXI_GP0 1
ad_ip_parameter sys_ps7 CONFIG.PCW_USE_S_AXI_HP1 1   ;# RX DMA → DDR
ad_ip_parameter sys_ps7 CONFIG.PCW_USE_S_AXI_HP2 1   ;# TX DMA → DDR
# PS SPI0 经 EMIO 出 PL（AD9361 寄存器通道）
ad_ip_parameter sys_ps7 CONFIG.PCW_SPI0_PERIPHERAL_ENABLE 1
ad_ip_parameter sys_ps7 CONFIG.PCW_SPI0_SPI0_IO EMIO
# PS GPIO 经 EMIO（ENSM/GPIO 控制通道，64bit）
ad_ip_parameter sys_ps7 CONFIG.PCW_GPIO_EMIO_GPIO_ENABLE 1
ad_ip_parameter sys_ps7 CONFIG.PCW_GPIO_EMIO_GPIO_IO 64
# PL→PS 中断
ad_ip_parameter sys_ps7 CONFIG.PCW_USE_FABRIC_INTERRUPT 1
ad_ip_parameter sys_ps7 CONFIG.PCW_IRQ_F2P_INTR 1
# ---- 预设中已就绪、直接沿用的部分（核对即可）----
# DDR3L 1GB/32bit/1066：MT41K256M16 RE-125 + 全套校准参数（写均衡/读门/数据眼已使能）
# UART1=MIO48/49@115200（控制台）ENET0=MIO16..27 RGMII 1000M + MDIO 52/53 + 复位 MIO51
# SD0=MIO40..45(CD=MIO47, 启动卡)  QSPI=MIO1..6+FBCLK MIO8(x4)  USB0=MIO28..39
```

> ⚠ 该预设出自米联客教程体系（文件名带 7015 字样）。PS/MIO/外设布局由底板决定、7015/7020 核心板共用底板时应一致，但 **DDR 走线校准参数与核心板布线相关**——若手头有 7020 版教程的同名 tcl，以 7020 版为准；否则首次启动必须跑 DDR 写均衡测试（Vivado DDR Calibration / 长时间内存测试）确认。

其余 BD 内容相对 zc702 模板的改动：
- **删**：`axi_hdmi_clkgen/axi_hdmi_core/axi_hdmi_dma`、`axi_spdif_tx_core/sys_audio_clkgen`、PS DMA0、`spi1`（PMOD）相关；
- **留**：`axi_iic_main`（改为不用 board flow，直接把 `iic` 接口连到顶层 `iic_scl/sda`，中断接 In14）、`axi_sysid_0`+`rom_sys_0`、`sys_concat_intc`、两级 `proc_sys_reset`；
- **不动**：`source ../common/fmcomms2_bd.tcl` 原样引入全部数据通路（含 `axi_ad9361`、TDD、wfifo/cpack/rfifo/upack、两个 dmac、HP1/HP2 互连、中断 13/12、地址分配），以及 `ad_ip_parameter axi_ad9361 CONFIG.ADC_INIT_DELAY 23`。

#### 4.2.4 `Makefile`

```makefile
PROJECT_NAME := fmcomms2_mlkl17020

M_DEPS += ../common/fmcomms2_bd.tcl
M_DEPS += ../../scripts/adi_pd.tcl
M_DEPS += ../../common/mlkl17020/mlkl17020_system_constr.xdc   # 若把公共约束放 common
M_DEPS += ../../common/mlkl17020/mlkl17020_system_bd.tcl
M_DEPS += ../../../library/common/ad_iobuf.v
M_DEPS += ../../../library/axi_ad9361/axi_ad9361_delay.tcl

LIB_DEPS += axi_ad9361
LIB_DEPS += axi_dmac
LIB_DEPS += axi_sysid
LIB_DEPS += sysid_rom
LIB_DEPS += util_pack/util_cpack2
LIB_DEPS += util_pack/util_upack2
LIB_DEPS += util_rfifo
LIB_DEPS += util_tdd_sync
LIB_DEPS += util_wfifo
LIB_DEPS += xilinx/util_clkdiv
# 已删：axi_clkgen/axi_hdmi_tx/axi_spdif_tx（HDMI/SPDIF 裁剪）

include ../../scripts/project-xilinx.mk
```

### 4.3 构建与产物

```bash
cd hdl/projects/fmcomms2/mlkl17020
make                          # 生成 Vivado 工程并跑完综合/实现/出 bit
# 产物：
#   projects/fmcomms2/mlkl17020/fmcomms2_mlkl17020.runs/.../*.bit
#   XSA（Vivado 2021.2 导出硬件，含 PS 配置，给 Vitis/no-OS/Linux 用）
```

检查点：① Implementation Timing **WNS≥0**；② utilization 与 §2.7 预算同量级；③ DRC 无 LVDS/银行电压冲突（VADJ=2.5V 前提下 bank34/35 全部 LVDS_25/LVCMOS25）。

### 4.4 调试建议
- 首次上电用 ILA 抓 `rx_clk_in/rx_frame_in/rx_data_in`（或先用 `axi_ad9361` 的 PN31 校验寄存器替代 ILA：no-OS/Linux 都有 PN 检测接口，链路对齐错误会直接报出）；
- 若 SPI 无响应，按集成笔记 §6 顺序排查：Y21→DS21→电源→RESETB→SPI 回读。

---

## 5. 阶段二：裸机（no-OS）软件设计

### 5.1 工程来源与结构

ADI no-OS `2021_R2` 分支，工程为 **`projects/ad9361`**（已核实；旧资料里的 `projects/fmcomms2` 已更名）：

```
no-OS/projects/ad9361/
├── builds.json      # 构建变体：demo / iio(TINYIIOD) / dma-example / dma-irq-example
├── src/
│   ├── main.c       # 控制台应用（调谐/增益/采样率/DDS/采集命令）
│   ├── parameters.h # 时钟/地址/GPIO 参数（按 XSA 生成）
│   └── app_config.h
└── src.mk           # 驱动清单：ad9361.c/ad9361_api.c + axi_adc/dac/dmac + 平台层(xilinx)
```

构建变体选择：

| 变体 | 用途 | 建议时点 |
|---|---|---|
| `demo` | 基础控制台（调 init、频率、增益、DDS） | 首次点亮 |
| `dma-example` / `dma-irq-example` | DMA 收发示例（采集/回放代码范本） | 验证数据链 |
| `iio`（TINYIIOD） | 裸机上跑微型 iiod，**PC 端 libiio/iio_attr/Oscilloscope 直接网络连接** | Linux 前的"预演"，提前验证 IIO 工具链与 DTS 无关的 API 层 |

### 5.2 MLK 移植

1. 用 Vivado/Vitis 2021.2 打开 XSA 建 platform（或按 no-OS 的 xilinx 平台流程直接引用 XSA）；
2. `parameters.h` 关键项核对：`XPAR_` 地址宏（§2.5 表）、SPI 采用 PS SPI0（EMIO）平台驱动、GPIO EMIO 编号（§2.3 表）、采样时钟链与 `ADC_INIT_DELAY`；
3. ENSM GPIO 由 no-OS 的 gpio 抽象（`no_os_gpio`）经 EMIO 驱动——编号同 §2.3；
4. 板级首步代码（`main()` 最早处）保证 §2.6 时序：方案 A 下 bit 已置 Y21=1，代码只需 `mdelay(100)` 后再碰 AD9361。

### 5.3 软件分层（no-OS）

```
应用层      main.c 控制台 / dma-example / TINYIIOD
────────────────────────────────────────────
API 层      ad9361_api.c   （AD9361_InitParam 结构体：本项目的"射频配置单一事实源"）
驱动层      ad9361.c       （~4千行：PLL/滤波器/校准/AGC/ENSM 全套）
            axi_adc_core / axi_dac_core / axi_dmac （对应 PL IP 寄存器）
平台层      xilinx_axi_io / xilinx_spi(EMIO) / xilinx_gpio / delay
────────────────────────────────────────────
硬件        XSA 描述的 PS+PL
```

**关键配置结构体**（`AD9361_InitParam`，节选——初期建议值）：

| 参数 | 建议值 | 说明 |
|---|---|---|
| 参考频率 | 40 MHz | 板载晶体 |
| 双工 | FDD（`FDD` 模式位） | 先 FDD 独立收发，验证最简 |
| 采样率 | 25 MSPS（DATA_CLK=100MHz） | 起步值；后改 61.44M 拉满 |
| RF 带宽 | 18 MHz | 与采样率匹配 |
| RX LO / TX LO | 2.4 GHz（或目标频段） | |
| FIR | 默认表（ad9361.c 内置） | 后用 ADI FIR 向导重生成 |
| AGC | 慢速 MGC 起步 | 排查期增益固定最稳 |
| 校准 | 全开（BB DC/RF DC/正交/TX 调谐/QEC） | 每次频率/增益变更后重跑 |

### 5.4 验证序列（按序执行，每步过了再下一步）

1. **SPI 通路**：读 AD9361 版本寄存器（0x028）回读值正确；
2. **I2C**：总线扫描出 0x20（AD7291）/0x50（EEPROM），读 AD7291 各电源轨电压正常；
3. **初始化**：`ad9361_setup()` 一次通过（BB/RF PLL 锁定、校准无报错、ENSM 进 FDD）；
4. **RX 链路**：PN31 模式校验通过（PL 对齐正确）→ 实采：天线口接信号源（**≤−30 dBm，注意 2.5dBm 绝对上限**），采集数据在 PC 端 MATLAB/Python 验证：单音频谱位置正确、IQ 平衡、噪声底合理；
5. **TX 链路**：DDS 单音 2.4GHz@0dB 增益 → 频谱仪（或另一台 SDR/衰减器+接收机）验证载波与杂散；再 DMA 循环回放一段 chirp/波形文件；
6. **DMA 压力**：`dma-irq-example` 连续采集无丢样（对齐计数/PN 连续）。

---

## 6. 阶段三：Linux 设计

### 6.1 方案总览

**PetaLinux 2021.2 自建系统 + ADI 内核（2021_R2 分支）+ 自定义设备树**。米联客 V22 的 `3-4_ex_soc_linux` PetaLinux 例程可作为 MLK 板基础系统参考（PS 外设 DTS/UBOOT 配置），但**内核必须换 ADI 树**——AD9361 的 AXI 数据面驱动（`cf_axi_adc` 系列）不在 Xilinx/主线内核里。

```
BOOT.BIN = fsbl(elf) + fmcomms2_mlkl17020.bit + u-boot
SD卡: BOOT.BIN + boot.scr + image.gz(ADI内核+MLK设备树) + rootfs(ext4: libiio/iiod/网络工具)
```

### 6.2 启动链与外设

沿用 7015FA 预设的 PS 外设（全部 Linux 主线原生支持）：UART1 控制台、ENET0 千兆（⚠ PHY 为 RJ45 模块内置，需实测型号——多为 RTL8211E，主线 `realtek` PHY 驱动支持）、SD0 启动、QSPI 固化（量产阶段把 BOOT.BIN 烧 W25Q128，16MB 足够放压缩 bit ~4MB+内核）、USB0。

### 6.3 设备树（DTS）设计

蓝本：ADI 内核 `arch/arm/boot/dts/zynq-zc702-adv7511-ad9361-fmcomms2-3.dts`（2021_R2 分支已核实，绑定与 2022/2023 线一致）。MLK 版差异与结构如下：

```dts
// zynq-mlkl1-7020-ad9361-fmcomms3.dts（骨架）
/dts-v1/;
#include "zynq-7000.dtsi"                 // Xilinx 公共 SoC 定义
// MLK 板级 dtsi（自建，参考米联客 V22 Linux 例程 + 7015FA MIO 树）：
//   uart1(e0001000, MIO48/49, 115200)、gem0(e000b000, RGMII, mdio MIO52/53, phy@?)
//   sdhci(e0100000, MIO40-45, cd-gpio MIO47)、qspi、usb0、gpio
//   clkc：fclk0=100MHz 固定时钟（DT 里 dmas 时钟引用 <&clkc 16>）

/ {
  model = "MLK-L1-7020 + AD-FMCOMMS3-EBZ";
  fpga_axi: fpga-axi@0 {                  // PL AXI 总线容器
    compatible = "simple-bus";
    ranges;
    #address-cells = <1>; #size-cells = <1>;

    rx_dma: dma@7c400000 {
      compatible = "adi,axi-dmac-1.00.a";
      reg = <0x7c400000 0x1000>;
      interrupts = <0 57 IRQ_TYPE_LEVEL_HIGH>;      // §2.5 中断表
      clocks = <&clkc 16>;                            // FCLK0
      adi,channels { /* 64bit stream→memory，照抄 zc702 蓝本 */ };
    };
    tx_dma: dma@7c420000 { /* 同上，interrupts = <0 56 ...>，memory→stream */ };

    cf_ad9361_adc_core_0: cf-ad9361-lpc@79020000 {
      compatible = "adi,axi-ad9361-6.00.a";
      reg = <0x79020000 0x6000>;
      dmas = <&rx_dma 0>;  dma-names = "rx";
      spibus-connected = <&adc0_ad9361>;             // 关联 SPI 设备节点
    };
    cf_ad9361_dac_core_0: cf-ad9361-dds-core-lpc@79024000 {
      compatible = "adi,axi-ad9361-dds-6.00.a";
      reg = <0x79024000 0x1000>;
      clocks = <&adc0_ad9361 13>;  clock-names = "sampl_clk";
      dmas = <&tx_dma 0>;  dma-names = "tx";
    };
    axi_iic_0: i2c@41600000 {                        // FMC I2C
      compatible = "xlnx,xps-iic-2.00.a";            // Xilinx AXI IIC 绑定
      reg = <0x41600000 0x1000>;
      interrupts = <0 58 IRQ_TYPE_LEVEL_HIGH>;
      #address-cells = <1>; #size-cells = <0>;
      ad7291@20 { compatible = "adi,ad7291"; reg = <0x20>; };   // ⚠地址待扫描确认
      eeprom@50 { compatible = "at24,24c02"; reg = <0x50>; };
    };
  };
};

&spi0 {                        // PS SPI0 (EMIO) → AD9361
  status = "okay";
  adc0_ad9361: ad9361@0 {
    compatible = "adi,ad9361";
    reg = <0>;
    spi-max-frequency = <25000000>;
    /* 时钟/校准/增益等子节点：照抄 ADI 蓝本 adi-fmcomms2.dtsi */
    en_agc-gpios = <&gpio0 98 0>;
    sync-gpios    = <&gpio0 99 0>;
    reset-gpios   = <&gpio0 100 0>;
    enable-gpios  = <&gpio0 101 0>;
    txnrx-gpios   = <&gpio0 102 0>;
  };
};
// 相对 zc702 蓝本删除：adv7511(HDMI)、spdif、lo_pll0_*_adf4351(FMCOMMS3 无外部LO)、pmod spi1
```

> 设备树 compatible 串与 bit 里 IP 版本由驱动运行时校验（`axi_sysid` 亦同）——**DTS、bit、内核三者必须同源同版本**，这正是 §1.4 版本矩阵锁定的原因。

### 6.4 PetaLinux 工程步骤（概要）

```bash
petalinux-create --type project --template zynq --name mlk_sdr
cd mlk_sdr
petalinux-config --get-hw-description=<XSA目录>     # 导入阶段一 XSA
#   → Subsystem AUTO Hardware Settings / DTG 设置；启动介质 SD
# 内核换成 ADI 树：
#   Linux Components Selection → kernel → external source
#   External source = ../linux (git clone -b 2021_R2 analogdevicesinc/linux)
#   （或 petalinux-config -c kernel 后在 menuconfig 确认：
#     CONFIG_IIO/AD9361/AXI_DMAC/CF_AXI_ADC 等已随 ADI 默认配置启用）
# 设备树：用 §6.3 的 DTS 替换 system-user.dtsi（含 fpga_axi 全部节点）
# rootfs：勾选 libiio、libiio-iiod、iio-tools（iio_attr/iio_readdev/iio_reg）、
#         python3、libiio-python、gcc（板上调程序可选）、iperf3
petalinux-build
petalinux-package --boot --fsbl images/linux/zynq_fsbl.elf \
    --fpga fmcomms2_mlkl17020.bit --u-boot --force
# 产物 images/linux/BOOT.BIN + image.ub → 拷入 FAT 分区 + rootfs.ext4 拷入 ext4 分区
```

### 6.5 用户空间软件栈与验证

| 层 | 组件 | 验证命令 |
|---|---|---|
| 驱动 | `ad9361`（SPI 设备）+ `cf_axi_adc/dds`（PL ADC/DAC 核）+ `axi-dmac`（DMA）+ `xilinx ps spi/gpio/iic` | `dmesg \| grep -i ad9361`；`ls /sys/bus/iio/devices/` |
| IIO 核心 | iiod 守护进程 | `iio_info`（应见 `cf-ad9361-lpc` ×2 与 `ad9361` PHY） |
| 命令行 | iio_attr / iio_readdev / iio_reg | 采样 1MB：`iio_readdev -b 1024 -s 65536 cf-ad9361-lpc > rx.bin` |
| PC 端 | libiio（网络后端）+ **IIO Oscilloscope**（装在 PC，Context 填板子 IP） | 频谱/时域/星座实时显示，FIR/调谐 GUI 调参 |
| 自研应用 | C/C++(libiio) 或 Python(pyiio) | 例：网络频谱监测、波形回放、LTE/WB 波形发生 |

> IIO Oscilloscope 强烈建议跑在 **PC 端走网络**（`IIOD_REMOTE=板IP`），板子只跑 iiod——省去板端 GUI/HDMI 的全部复杂度（这也是阶段一裁剪 HDMI 的原因）。

### 6.6 no-OS → Linux 的资产复用

- **bit 与 XSA 完全复用**（PL 不动）；
- 射频参数：no-OS 的 `AD9361_InitParam` ↔ Linux 的 IIO 属性（`out_voltage_sampling_frequency` 等）一一对应，no-OS 阶段调好的滤波器表/校准经验直接平移；
- 阶段二的 `iio`(TINYIIOD) 变体已提前验证了 libiio 应用层代码，Linux 化后应用零改动。

---

## 7. 阶段四：扩展路线（按需）

| 方向 | 做法 | 插入点 |
|---|---|---|
| 自定义 DSP（DDC/DUC/滤波/帧协议） | 在 `util_wfifo`↔`util_cpack2`（RX）与 `util_upack2`↔`util_rfifo`（TX）之间插入自有 IP（AXI-Stream 4ch×16b 接口约定） | `common/fmcomms2_bd.tcl` 复制为 `fmcomms2_mlkl17020_bd.tcl` 后改造——不再引用 common |
| 大速率采集/回放 | 双缓冲/描述符链；HP 口 FIFO 深度调优；必要时 2R2T→1R1T 换带宽 | DMA 参数 |
| TDD 收发（雷达/时分体制） | 启用 `util_tdd_sync`（BD 中已在），寄存器编排 TX/RX 窗口；ENSM 用 ENABLE/TXNRX 引脚实时翻转 | no-OS 有 TDD 状态机驱动；Linux 有 `axi-ad9361-tdd` 绑定 |
| 系统定时的统一参考 | 40MHz→锁相改造或外参考注入（FMCOMMS3 需改焊 C113，见集成笔记 §2.2） | 硬件 |
| 多通道/多板同步 | SYNC_IN 机制、CLK_OUT 分发 | 集成笔记 §1.4 |
| 触发/时间戳 | 自研触发 IP 挂 GP0，事件打 div_clk 时戳 | 控制面 |

---

## 8. 风险与未决事项

继承《集成笔记》§7 全部条目（VADJ 默认档、AD7291 地址、R556 导通等），新增：

| # | 事项 | 影响 | 对策 |
|---|---|---|---|
| 1 | ⚠ `7015FA.tcl` 出自 7015 教程体系，DDR 校准参数与核心板布线相关 | DDR 稳定性 | 找 7020 版同名文件替换；否则上板先跑 DDR 校准+memtester 长测 |
| 2 | ⚠ FMC I2C 上拉：子卡 R211/212 DNI，MLK 底板 R7/U7 网络上是否有上拉未证实 | 监测面 I2C 不通（不影响数据/控制面） | XDC `PULLUP` 弱上拉试跑；不行飞线 2.2kΩ 到 3.3V |
| 3 | ⚠ 以太网 PHY 具体型号（RJ45 模块内置） | Linux 网口 | 查米联客原理图确定 PHY 与复位脚，DTS mdio 节点适配 |
| 4 | Vivado 版本已选定 2021.2（hdl 分支 `hdl_2021_r2` 官方支持，已核实）；若 V22 米联客教程工程为其他版本，双版本可共存 | 教程工程与 SDR 工程分立 | SDR 工程严格锁定 hdl_2021_r2；勿与米联客教程工程混用分支 |
| 5 | WSL2 下 PetaLinux/JTAG 的兼容性 | 构建与下载 | PetaLinux 在 WSL2 通常可用；JTAG 用 usbipd 或 Windows 侧 Hardware Manager |
| 6 | ADI 老分支社区支持有限 | 排障周期 | EngineerZone 存档丰富（fmcomms2+zynq 是最经典组合）；本文档已预核实全部关键事实 |
| 7 | `fmc_pg_c2m` 方案 A 下，bit 加载瞬间子卡即上电 | 无（设计意图内） | 若需软件掌上电时序改 §2.6 方案 B |

---

## 9. 文档与工程目录规划

```
SDR/zynq/                                # 设计文档主场
├── FMCOMMS3_AD9361_与_MLK-L1-7020_Vivado集成笔记.md   # 引脚/硬件（已完成）
├── AD9361_SDR收发机总体架构设计.md                    # 本文
├── hdl/        (git, hdl_2021_r2)       # + projects/fmcomms2/mlkl17020/
├── no-OS/      (git, 2021_R2)           # + projects/ad9361 移植适配
├── linux/      (git, 2021_R2)           # 仅取 DTS 参考
├── petalinux/mlk_sdr/                   # PetaLinux 工程
└── docs/                                # 阶段验证记录（每阶段出口判据的实测留痕）
```

工作原则：**每阶段出口判据留档进 `docs/`**（截图/日志/数据文件），bit+源码+DTS+软件统一打 tag（如 `p1-vivado-pass`、`p2-noos-pass`）。

---

## 10. 关键事实核实记录（2026-10-22/23）

| 事实 | 来源 |
|---|---|
| **hdl 2021_R2 官方支持 Vivado 2021.2，且 Reference links 指定配套 Linux/no-OS 同为 2021_R2 分支** | GitHub Releases: `analogdevicesinc/hdl` tag `2021_R2` 发布说明原文 |
| **hdl `hdl_2021_r2` 分支存在 `projects/fmcomms2/zc702`，Makefile 与 2022 线同构** | github.com/analogdevicesinc/hdl, branch `hdl_2021_r2` |
| **no-OS `2021_R2` 分支工程为 `projects/ad9361`（builds.json/src 结构同 2022 线）** | github.com/analogdevicesinc/no-OS |
| **ADI Linux `2021_R2` 分支存在 zc702+fmcomms2 DTS，绑定与 2022/2023 线一致** | `linux/arch/arm/boot/dts/zynq-zc702-adv7511-ad9361-fmcomms2-3.dts@2021_R2` |
| hdl `hdl_2022_r2` 分支存在 `projects/fmcomms2/zc702`（system_top/XDC/Makefile/system_bd 全文已取回分析，作为 2021 线同构参照） | github.com/analogdevicesinc/hdl, branch `hdl_2022_r2` |
| fmcomms2 数据通路：wfifo→cpack2→dmac(HP1) / dmac(HP2)→upack2→rfifo；util_clkdiv ÷4(2R2T)/÷2(1R1T)；中断 ps-13/ps-12 | `projects/fmcomms2/common/fmcomms2_bd.tcl` 原文 |
| PS 侧：SPI0/SPI1 EMIO、GPIO EMIO 64bit、FCLK0=100M/FCLK1=200M、AXI IIC 0x41600000 | `projects/common/zc702/zc702_system_bd.tcl` 原文 |
| DATA_CLK = 4×fs（2R2T）/2×fs（1R1T） | UG-570 Fig.79（EngineerZone 113270 佐证）；hdl 工程注释同 |
| no-OS 分支（2021_R2/2022_R2 均核实）工程为 `projects/ad9361`，变体 demo/iio/dma-example/dma-irq-example，硬件目标含 fmcomms2_zc702 | github.com/analogdevicesinc/no-OS, `builds.json` 原文 |
| Linux DTS：`zynq-zc702-adv7511-ad9361-fmcomms2-3.dts`，compatible=`adi,axi-ad9361-6.00.a`/`adi,axi-ad9361-dds-6.00.a`/`adi,axi-dmac-1.00.a`，IRQ 57/56，GPIO 98~102 | github.com/analogdevicesinc/linux（分支 2021_R2/2023_R2 均核实，绑定一致） |
| MLK PS7 权威配置（DDR3L 校准参数、MIO 树、外设） | 本地 `V22/.../06_doc/7015FA.tcl`（米联客官方教程） |
| ZC702 = XC7Z020CLG484，与 MLK 板同器件 | Xilinx 官方 / ADI wiki |

## 11. 参考资料

- ADI HDL 用户指南与 fmcomms2 工程：<https://analogdevicesinc.github.io/hdl/projects/fmcomms2/index.html>
- ADI no-OS：<https://github.com/analogdevicesinc/no-OS>（分支 2021_R2）
- ADI Linux：<https://github.com/analogdevicesinc/linux>（分支 2021_R2）；libiio：<https://github.com/analogdevicesinc/libiio>
- ADI Wiki FMCOMMS3：<https://wiki.analog.com/resources/eval/user-guides/ad-fmcomms3-ebz>
- AD9361 Data Sheet Rev.G（本地 `ad9361.pdf`）；**UG-570** AD9361 User Guide（建议下载，寄存器/校准细节）
- EngineerZone（fmcomms2+zynq 历史问题库）：<https://ez.analog.com>
- 本地：`ad-fmcomms3-ebz-designsupport.zip`（子卡原理图）、`/mnt/c/Users/me/seme5/SDR/V22/`（米联客教程体系，含 Linux 例程与 7015FA.tcl）
