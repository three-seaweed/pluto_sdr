# GNU Radio + AD9361（Zynq）软件环境设计方案

> 版本：v1.0（2026-10-31）
> 本文是《AD9361_SDR收发机总体架构设计.md》的**子文档**，聚焦"阶段三 Linux"中**尚未覆盖的 GNU Radio 集成**部分。Linux/IIO 基线环境（PetaLinux 工程、ADI 内核、设备树、iiod/libiio）已在总体架构文档 §6 详述，本文直接引用、不重复，仅在 §4 列出与 GNU Radio 相关的增量配置。
>
> **配套文档（先读）**：
> - 《AD9361_SDR收发机总体架构设计.md》§6 —— PetaLinux + ADI 内核 + IIO 设备树基线（本文直接引用）
> - 《FMCOMMS3_AD9361_与_MLK-L1-7020_Vivado集成笔记.md》—— 引脚/XDC/Y21 上电（本文不重复）
>
> **核实声明**：AD9361 内核驱动（`drivers/iio/adc/ad9361.c@2021_R2`）与 ADI 参考设备树（`dts-reference/zynq-zc702-adv7511-ad9361-fmcomms2-3.dts`）的关键事实已在线核对（2026-10-31，见 §10）。设备树移植手法（§4.2）基于本板 MLK 官方 PetaLinux 例程 `V22/03_soc_demo/3-4_ex_soc_linux/04_ex_linux_petalinux_L1_7020.zip`（Chapter 6/7 `system-user.dtsi`）+ 米联客 PetaLinux 手册 PDF + 7015FA.tcl PS 配置实证（2026-11-01 本地核实，见 §10）。gr-iio / ad9361-iiostream 机制属 ADI+GNU Radio 既有生态，已据其公开架构描述，标注 ⚠ 的需在目标板实测确认。

---

## 1. 目标与一个必须先澄清的前提：关于"USB"

### 1.1 目标
在 MLK-L1-7020 + AD-FMCOMMS3-EBZ（AD9361）上，让 **GNU Radio** 通过 **IIO 子系统**找到并控制 AD9361，完成收发：
1. Zynq 侧：PetaLinux + ADI 内核（IIO 驱动）跑通，AD9361 上电、校准、可调谐；
2. 数据面：PL 的 AXI DMA 把 LVDS 采样搬进 DDR，经 IIO buffer 暴露给用户态；
3. GNU Radio 侧：gr-iio 后端经 `ad9361-iiostream` 拉流，调谐/增益经 IIO 属性控制；
4. 链路：明确 GNU Radio 进程与 Zynq IIO 之间的物理/逻辑连接方式。

### 1.2 ⚠ 重要澄清：AD9361 不是 USB 设备，数据面不能用 USB

用户原始需求为"让 GNU Radio 能**通过 USB** 找到并控制 AD9361"。这里必须先纠正一个常见误解——**AD9361 与 Zynq 之间没有 USB 连接**：

- **物理连接**：FMCOMMS3 子卡经 **FMC（FMC-LPC）** 接入 Zynq PL，走的是 **LVDS 数据差分对 + SPI 控制**（见总体架构文档 §2.1/§2.8）。AD9361 的寄存器控制走 SPI（PS SPI0 EMIO 出 PL），采样数据走 LVDS → PL 内 `axi_ad9361` → `axi_dmac` → AXI HP → DDR。**全程不经过 USB**。
- **带宽不匹配**：2R2T 满载 61.44 MSPS 时，PL 打包为 4 通道 × 16 bit = 8 字节/采样，原始码率 = 61.44M × 8 B ≈ **492 MB/s ≈ 3.93 Gbps**。而 Zynq-7000 的 USB 控制器是 **USB 2.0**（480 Mbps 理论、~300 Mbps 实际 ≈ 37 MB/s），**相差约 13 倍**，物理上无法承载满载 I/Q。
- **"找到并控制"的模型不适用**：RTL-SDR/HackRF 这类 USB SDR 是"插 USB 即被 GNU Radio 发现"。AD9361 是 FMC 子卡上的裸芯片，必须由 Zynq 侧 Linux+IIO 驱动先把它跑起来，GNU Radio 才能经 IIO 访问——**发现机制是 IIO 子系统，不是 USB 枚举**。

**因此本文的"USB"按三种现实情况分别处理**（详见 §6）：

| 情况 | 含义 | 可行性 |
|---|---|---|
| A. 误解 | 以为 AD9361 是 USB SDR | ❌ 物理上不成立，需改架构理解 |
| B. 主机 PC 经 USB 连 Zynq | Zynq 作 USB gadget（RNDIS/CDC-Ethernet），主机 GNU Radio 走虚拟网络远程控制 | ⚠ 仅低采样率可行（≤5 MSPS 2R2T / ≤10 MSPS 1R1R），满载不可行 |
| C. 主机 PC 经以太网连 Zynq | ADI 官方推荐路径，千兆网 | ✅ 全速率可行（受网口带宽，61.44 MSPS 2R2T 约 492 MB/s < 千兆 125 MB/s 上限需实测，详见 §6.3） |

**推荐**：默认走 **情况 C（以太网）**；若主机只有 USB 口、且只需低速率演示/控制，走 **情况 B（USB RNDIS）**，并接受采样率上限。**不要让"USB"成为全速率数据通路的约束**。

---

## 2. 系统架构：GNU Radio 在链路中的位置

### 2.1 数据/控制分离的两条 IIO 设备

AD9361 在 Linux IIO 里是**两个设备**，职责不同（这是理解 GNU Radio 集成的关键）：

```
                         ┌──────────────────────────────────────────────────────────────┐
                         │                      Zynq PS (ARM, Linux)                    │
                         │                                                          │
  ┌─────────┐  FMC/LVDS │  PL: axi_ad9361 ──▶ axi_dmac ──AXI HP──▶ DDR3L              │
  │ AD9361  │◀──────────┼──▶ (PHY+DDS)        (DMA)                │                  │
  │(子卡)   │  SPI      │                                                │                  │
  └────┬─────┘          │                                                ▼                  │
       │                │      IIO subsystem (sysfs)              IIO buffer (DMA 搬进 DDR)   │
       │ SPI control    │                                                │                  │
       ▼                │                                                ▼                  │
  ┌─────────────────────┼──────────────────────────────────────────────────────┐         │
  │ ad9361-phy  ◀──控制通道──┐ (SPI驱动, gain/频率/校准属性, 无DMA buffer)       │         │
  │ cf-ad9361-lpc        ◀──数据通道──┐ (PL ADC核驱动, IIO buffer=RX DMA)        │         │
  │ cf-ad9361-dds-core-lpc ◀─────────┘ (PL DAC核驱动, IIO buffer=TX DMA)         │         │
  └───────────────────────────────────────────────────────────────────────────┘         │
                                        │ libiio / ad9361-iiostream                    │
                                        ▼                                              │
                               ┌──────────────────┐                                    │
                               │ ad9361-iiostream │ (用户态, 桥接 IIO buffer↔管道)     │
                               └────────┬─────────┘                                    │
                                        │ stdio pipe                                    │
                                        ▼                                              │
                               ┌──────────────────┐                                    │
                               │   gr-iio (IIO后端) │                                    │
                               │   Source/Sink     │                                    │
                               └────────┬─────────┘                                    │
                                        ▼                                              │
                               ┌──────────────────┐                                    │
                               │   GNU Radio      │                                    │
                               │   flowgraph      │                                    │
                               └──────────────────┘                                    │
```

**关键事实（已在线核对驱动源码 `ad9361.c@2021_R2`）**：
- `ad9361` 驱动是 **SPI 客户端驱动**（`ad9361_probe(struct spi_device *spi)`），匹配 SPI 设备名 `ad9361`（`spi_device_id` 表），注册为 IIO 设备 **`ad9361-phy`**。它只负责**控制**：经 SPI 读写 AD9361 寄存器，暴露 `in_voltage_rx1_freq_control_*`、`in_voltage_rx1_gain_control_*`、`out_voltage_tx1_frequency_control_*` 等属性。**它本身没有 DMA buffer 提供者**（源码中仅有 debugfs 里的 `simple_read_from_buffer`/`memory_read_from_buffer`，无 IIO buffer/DMA provider）——所以**采样数据不从这里来**。
- **数据流**由 PL 侧 IP 提供：`cf-ad9361-lpc`（RX，compatible `adi,axi-ad9361-6.00.a`，挂 `rx_dma`）与 `cf-ad9361-dds-core-lpc`（TX，compatible `adi,axi-ad9361-dds-6.00.a`，挂 `tx_dma`）。这两个 IIO 设备的 buffer 由 `axi-dmac` 驱动支持 DMA 搬进/搬出 DDR（总体架构文档 §6.5 已给验证命令 `iio_readdev -b 1024 -s 65536 cf-ad9361-lpc > rx.bin`）。
- `ad9361` 驱动 `probe` 时 `devm_clk_get(&spi->dev, NULL)` 取默认时钟（即设备树里 SPI 子节点挂的 `ad9361_clkin` 40MHz 参考时钟），另有可选 `reset`/`sync` GPIO（设备树已挂 GPIO 98~102）。

### 2.2 GNU Radio ↔ AD9361 的桥：`ad9361-iiostream`

GNU Radio 的 IIO 后端 **gr-iio**（`github.com/gnuradio/gr-iio`，提供 IIO Source/Sink 块）在面对 AD9361 时，**不直接读 IIO sysfs 的 DMA buffer**，而是调用 ADI 的 **`ad9361-iiostream`** 工具作为桥梁：

- `ad9361-iiostream`（来自 ADI Linux 树 `tools/iio/`）经 libiio 启用 `cf-ad9361-lpc`/`cf-ad9361-dds-core-lpc` 的 IIO buffer（触发源为 AD9361 数据时钟 `sampl_clk`），把 RX 采样写到 **stdout**、从 **stdin** 读 TX 采样写回 buffer；
- 同时经 `ad9361-phy` 的 IIO 属性完成调谐/增益配置（与 `ad9361-util` 共享同一套属性）；
- gr-iio 以**子进程**方式启动 `ad9361-iiostream`，用管道收发 I/Q，再喂进 GNU Radio 流图。

> ⚠ `ad9361-iiostream` 的确切命令行参数与 buffer 实现细节（是否经标准 IIO buffer API 还是直接开 AXI DMA char 设备）需在目标板用 `ad9361-iiostream --help` 与 `ad9361-util --help` 核对；其与 gr-iio 的参数映射见 §5.5。本节机制描述与 ADI 官方 FMCOMMS3+GNU Radio 公开架构一致。

---

## 3. 部署架构选项（含 USB 分析概要）

GNU Radio 进程可放在**两个位置**，对应不同数据通路：

| 方案 | GNU Radio 位置 | IIO 访问 | 数据通路 | 适用 |
|---|---|---|---|---|
| **A** | **Zynq 本机（ARM）** | 本地 IIO（sysfs/管道） | AD9361→PL→DDR→ad9361-iiostream→gr-iio，**全程在 Zynq 内** | ✅ 全速率、单机最简；推荐首选 |
| **B** | 主机 PC（x86） | gr-iio 远程后端（SSH 到 Zynq 跑 iiod/ad9361-iiostream） | 数据经网络回主机 | ✅ 全速率（需千兆网，见 §6.3） |
| **C** | 主机 PC（x86） | gr-iio 远程后端经 **USB RNDIS** | 数据经 USB 虚拟网回主机 | ⚠ 低采样率（USB 2.0 带宽上限） |

**决策树**：
1. 需要满载 61.44 MSPS 2R2T？→ 方案 A（Zynq 上跑 GNU Radio）或方案 B（千兆网，需实测网口是否吃得下 492 MB/s）。
2. 只需控制/低频演示、主机只有 USB？→ 方案 C（USB RNDIS），采样率压到 ≤5 MSPS。
3. 主机有网口且需图形化调试？→ 方案 B + IIO Oscilloscope 走网络（总体架构文档 §6.5 已述）。

> 下文 §4 给 Zynq 侧统一环境（方案 A/B/C 共用），§5 给 GNU Radio 侧，§6 专章分析 USB。

---

## 4. Zynq 侧软件环境（GNU Radio 相关增量）

> PetaLinux 工程搭建、ADI 内核替换、设备树基线**见总体架构文档 §6.3/§6.4**，本文只列**与 GNU Radio/USB 相关的增量**。

### 4.1 内核配置（menuconfig 关键项）

ADI 内核 `2021_R2` 默认已启用 IIO/AD9361/AXI-DMAC/CF-AXI-ADC 主体。GNU Radio + USB 方案需额外确认：

```
# IIO 主体（AD9361 流数据必需）
CONFIG_IIO=y
CONFIG_IIO_BUFFER=y
CONFIG_IIO_KLIB=y
CONFIG_IIO_TRIGGERS=y
CONFIG_IIO_DMA_ENGINES=y          # cf-ad9361 buffer 经 axi-dmac DMA
CONFIG_AD9361=y                   # ad9361-phy SPI 控制驱动
CONFIG_CF_AXI_ADC=y               # cf-ad9361-lpc / cf-ad9361-dds-core-lpc
CONFIG_AXI_DMAC=y                 # adi,axi-dmac-1.00.a（PL DMA 控制器）

# SPI/GPIO/时钟（PS 侧 AD9361 控制通道）
CONFIG_SPI=y
CONFIG_SPI_XILINX=y               # PS SPI0 (EMIO)
CONFIG_GPIO=y
CONFIG_XILINX_XPS_GPIO=y          # MIO GPIO (en_agc/sync/reset/enable/txnrx)
CONFIG_CLK_XILINXPS=y             # PS 时钟控制器 (clkc)

# USB gadget（仅方案 B USB-RNDIS 需要）
CONFIG_USB_GADGET=y
CONFIG_USB_CONFIGFS=y
CONFIG_USB_CONFIGFS_RNDIS=y       # 或 CONFIG_USB_RNDIS_DEVICE（旧式）
CONFIG_USB_CONFIGFS_CDC_ETHER=y   # 备选：CDC-Ethernet
CONFIG_USB_GADGET_DUMMY=y         # 调试用
CONFIG_USB_DWC2_HCD=y             # Zynq USB OTG 主机/设备控制器

# 网络（方案 B/C 远程后端需要）
CONFIG_IP_PACKET=y
CONFIG_PPP=y                       # SSH 远程后端依赖 sshd
# sshd 在 rootfs 里装 openssh-server
```

> 说明：方案 A（GNU Radio 在 Zynq 本机）**不需要 USB gadget 与网络远程后端**，但仍建议留 UART 控制台 + 一个网口用于调试。

### 4.2 设备树移植（两层：PS7 配置 + DTS 覆盖）

> 本节为设备树移植实操，基于三份已核实材料：(1) MLK PetaLinux 例程 `04_ex_linux_petalinux_L1_7020.zip`（Chapter 6/7 的 `system-user.dtsi`，**本板 L1-7020 官方工程**）；(2) 米联客 PetaLinux 手册 PDF；(3) 7015FA.tcl PS 配置 + ADI 参考设备树 `dts-reference/`。

**核心认知：MLK 的 PetaLinux 设备树是"最小覆盖"模式**——PS 外设全在 PetaLinux 由 XSA 自动生成的 `system-conf.dtsi` 里，`system-user.dtsi` 只做小覆盖。例程实证（Chapter 6）：

```dts
/include/ "system-conf.dtsi"   // ← PetaLinux 由 XSA 自动生成，含 PS 全部外设节点
/ { };
&sdhci0 { disable-wp; };        // ← 仅覆盖 SD 写保护
&sdhci1 { disable-wp; };
```

Chapter 7 进一步演示 PL 外设挂在 `amba_pl` 容器下的写法（`axi_ethernet_*` 节点）。**移植的本质 = 改 PS7 配置让 system-conf.dtsi 含所需外设 + 在 system-user.dtsi 叠加 AD9361 的 PL IP 节点**。

#### 4.2.1 第一层：PS7 配置（7015FA.tcl）—— 决定 system-conf.dtsi 内容

7015FA.tcl 是 MLK 权威 PS 预设。核实其**当前启用状态**（AD9361 移植需改动的项）：

| PS 外设 | 7015FA 现状 | AD9361 移植要求 | 改动 |
|---|---|---|---|
| **SPI0** | `EN_SPI0=0`/`SPI0_PERIPHERAL_ENABLE=0`/`EN_EMIO_SPI0=0`（**禁用**） | PS SPI0 EMIO 出 PL → AD9361 寄存器控制通道 | 启用 + EMIO |
| **GPIO** | `GPIO_PERIPHERAL_ENABLE=0`/`EMIO_GPIO_ENABLE=0`（**仅 MIO**） | PS GPIO EMIO 64bit → ENSM/reset/sync/enable/txnrx | 启用 EMIO 64bit |
| **FCLK0** | `FCLK_CLK0_BUF=FALSE`（**未缓冲**） | 100MHz → AXI DMA 时钟（DTS `clocks=<&clkc 16>`） | 缓冲 + 100MHz |
| **I2C0/1** | `PERIPHERAL_ENABLE=0`/`EMIO=0`（禁用） | FMC I2C 监控（AD7291/EEPROM）走 PL AXI IIC，**PS I2C 可选** | 可选启用 |
| ENET0 | `EN_ENET0=1`/125MHz/MIO（✅） | 千兆网（方案 B/C 远程用） | 保持 |
| SD0 | `ENABLE=1`/MIO40-45/CD MIO47（✅） | SD 启动 | 保持 |
| QSPI | `ENABLE=1`/125MHz（✅） | 固化 bit | 保持 |
| UART1 | `BAUD=115200`（✅） | 控制台 | 保持 |
| USB0 | 60MHz（✅，需确认 enable） | USB gadget（方案 C） | 保持 |

**7015FA.tcl 关键改动（叠加到原预设，其余保持）**：
```tcl
# SPI0 → EMIO（AD9361 寄存器通道）
CONFIG.PCW_EN_SPI0 {1}
CONFIG.PCW_SPI0_PERIPHERAL_ENABLE {1}
CONFIG.PCW_EN_EMIO_SPI0 {1}
#   引脚分配见集成笔记 §4.2（FMC SPI 引脚，LVCMOS25）

# GPIO → EMIO 64bit（ENSM/reset/sync/enable/txnrx 控制通道）
CONFIG.PCW_GPIO_PERIPHERAL_ENABLE {1}
CONFIG.PCW_GPIO_EMIO_GPIO_ENABLE {1}
#   引脚分配见集成笔记 §4.2（gpio_ctl/gpio_status，FMC GPIO）

# FCLK0 → 100MHz（AXI DMA 时钟）
CONFIG.PCW_FCLK_CLK0_BUF {TRUE}
CONFIG.PCW_FCLK_CLK0_FREQ {100}
```
> 改完在 Vivado PS7 里 apply，重新导出 XSA → PetaLinux 的 `system-conf.dtsi` 才会含 `spi0`/`gpio0`/`clkc`(FCLK0) 节点。**PS7 配置不改，system-conf.dtsi 就没有这些节点，AD9361 驱动 probe 不到。**

#### 4.2.2 第二层：system-user.dtsi 叠加 AD9361 节点

PetaLinux 启动后，`project-spec/meta-user/recipes-bsp/device-tree/files/system-user.dtsi` 是设备树覆盖入口。把 MLK 基线 + ADI 参考设备树（`dts-reference/`）合成 MLK-AD9361 版：

```dts
// MLK-L1-7020 + AD-FMCOMMS3 设备树覆盖（system-user.dtsi）
/include/ "system-conf.dtsi"     // PetaLinux 自动生成：PS 外设（UART1/ENET0/SD0/QSPI/USB0/spi0/gpio0/clkc）

// ---- PL 侧 AD9361 数据面 IP（来自 ADI fmcomms2 bit 的 XSA，MLK 基线 XSA 不含，需手填）----
/ {
    fpga_axi: fpga-axi@0 {
        compatible = "simple-bus";
        ranges;
        #address-cells = <1>; #size-cells = <1>;

        rx_dma: dma@7c400000 {                    // AXI DMA RX（device→memory）
            compatible = "adi,axi-dmac-1.00.a";
            reg = <0x7c400000 0x1000>;
            interrupts = <0 57 IRQ_TYPE_LEVEL_HIGH>;
            clocks = <&clkc 16>;                  // FCLK0（§4.2.1 已设 100MHz）
            adi,channels { /* 64bit stream→memory，照抄 ADI 蓝本 */ };
        };
        tx_dma: dma@7c420000 {                    // AXI DMA TX（memory→device）
            compatible = "adi,axi-dmac-1.00.a";
            reg = <0x7c420000 0x1000>;
            interrupts = <0 56 IRQ_TYPE_LEVEL_HIGH>;
            clocks = <&clkc 16>;
            adi,channels { /* 64bit memory→stream */ };
        };
        cf_ad9361_adc_core_0: cf-ad9361-lpc@79020000 {   // PL AD9361 ADC 核（RX 数据）
            compatible = "adi,axi-ad9361-6.00.a";
            reg = <0x79020000 0x6000>;
            dmas = <&rx_dma 0>;  dma-names = "rx";
            spibus-connected = <&adc0_ad9361>;
        };
        cf_ad9361_dac_core_0: cf-ad9361-dds-core-lpc@79024000 { // PL AD9361 DAC/DDS 核（TX）
            compatible = "adi,axi-ad9361-dds-6.00.a";
            reg = <0x79024000 0x1000>;
            clocks = <&adc0_ad9361 13>;  clock-names = "sampl_clk";
            dmas = <&tx_dma 0>;  dma-names = "tx";
        };
    };
};

// ---- AD9361 PHY（PS SPI0 EMIO → FMC → AD9361，控制通道）----
&spi0 {                                  // §4.2.1 已启用 SPI0 EMIO
    status = "okay";
    adc0_ad9361: ad9361@0 {
        compatible = "adi,ad9361";
        reg = <0>;
        spi-max-frequency = <25000000>;
        // 时钟/校准/增益/LVDS 时延等属性：照抄 ADI 蓝本 adi-fmcomms2.dtsi
        // （含 adi,2rx-2tx-mode-enable / adi,lvds-mode-enable / adi,rx-path-clock-frequencies 等）
        en_agc-gpios = <&gpio0 98 0>;
        sync-gpios    = <&gpio0 99 0>;
        reset-gpios   = <&gpio0 100 0>;
        enable-gpios  = <&gpio0 101 0>;
        txnrx-gpios   = <&gpio0 102 0>;
    };
};
// 40MHz 参考时钟节点（ADI 蓝本 adi-fmcomms2.dtsi 顶部）：
//   ad9361_clkin: clock@0 { compatible="fixed-clock"; clock-frequency=<40000000>; ... };
// GPIO 98~102 的 <&gpio0 N 0> 中 N 是 EMIO GPIO 的引脚索引，按集成笔记 §4.2 实际 FMC 引脚映射核对。
```

> **地址/中断一致性铁律**：`reg`/`interrupts`/`clocks` 必须与 Vivado bit 里 ADI IP 的实际地址/IRQ/时钟**完全一致**（这些值取自 ADI fmcomms2 工程，非 MLK 基线）。DTS、bit、内核三者同源同版本——正是 §1.4 版本矩阵锁定的原因。MLK 基线 XSA 不含 AD9361 PL IP，所以这些节点**只能手填**（照抄 ADI 蓝本），不能依赖 XSA 自动生成。

#### 4.2.3 内核切换（MLK stock → ADI Linux 2021_R2）

MLK PetaLinux 例程用 stock PetaLinux 内核，**不含 AD9361/cf-ad9361/axi-dmac 驱动**。移植时在 PetaLinux 里把内核换成 ADI 树（总体架构文档 §6.4 已述）：

```
Linux Components Selection → kernel → external source
External source = ../linux   # git clone -b 2021_R2 analogdevicesinc/linux
```
换核后 `system-conf.dtsi` 的生成器也会切到 ADI 内核树，但 PS 外设节点（UART/ENET/SD/USB）绑定一致，**只需追加 §4.2.2 的 AD9361 节点**。

#### 4.2.4 USB gadget 增量（仅方案 B USB-RNDIS）

内核加 `CONFIG_USB_GADGET`/`CONFIG_USB_CONFIGFS_RNDIS`（§4.1）。设备树需补 USB PHY 节点（米联客手册 page 71 实证）：

```dts
/ {
    usb_phy0: phy0@e0002000 {
        compatible = "ulpi-phy";
        #phy-cells = <0>;
        reg = <0xe0002000 0x1000>;
        view-port = <0x0170>;
        drv-vbus;
    };
};
&usb0 {
    status = "okay";
    dr_mode = "peripheral";   // ⚠ 手册例程用 "host"，gadget 模式须改 peripheral
    usb-phy = <&usb_phy0>;
};
// configfs 自动建 gadget，init 脚本绑 UDC（见 §4.4）
```
> configfs USB gadget 在 PetaLinux 2021.2（内核 5.10 LTS 系）可用。若用旧式绑定则需手填 `usb_gadget` 子节点。

### 4.3 用户态工具链（rootfs 必装）

| 工具 | 来源 | 用途 |
|---|---|---|
| `libiio` / `libiio-iiod` | ADI（随内核配套） | IIO 本地/网络后端库 |
| `iiod` | ADI | IIO 远程守护进程（方案 B/C 主机连板子用） |
| `iio_info` `iio_attr` `iio_readdev` `iio_reg` | `iio-tools` | 设备/属性探查、裸采验证 |
| `ad9361-util` | ADI `tools/iio/` | AD9361 调谐/增益/校准命令行 |
| `ad9361-iiostream` | ADI `tools/iio/` | **gr-iio 流数据桥梁**（关键） |
| `openssh-server` | distro | 方案 B/C gr-iio 远程后端依赖 |
| `iperf3` | distro | 链路带宽实测 |
| `gcc` `g++` `python3` | distro | 板上自研/调试（方案 A 跑 GNU Radio 需要） |

> ⚠ `ad9361-iiostream` / `ad9361-util` 在 ADI 内核树的确切构建路径随分支略有差异，构建时在 `linux/tools/iio/` 下 `make` 确认；若单独发行，可从 ADI wiki 的 FMCOMMS3 软件包获取。

### 4.4 启动与初始化脚本（rootfs /etc/init.d）

方案 A（本机 GNU Radio）初始化顺序：
```bash
# 1. FPGA bit 加载（若 bit 已烧 QSPI 则跳过）
#    petalinux 下由 fsbl 加载 bit；或运行时用 xc3sprog/devmem 重载
# 2. 确认 AD9361 上电（Y21=1 子卡使能，见集成笔记）
# 3. IIO 设备就绪检查
iio_info 2>/dev/null | grep -i "ad9361\|cf-ad9361"
# 4.（可选）启动 iiod 供远程客户端
iiod -r 0.0.0.0
```

方案 B/C（USB 远程）初始化额外步骤：
```bash
# 5. 启动 SSH（gr-iio 远程后端用）
/usr/sbin/sshd
# 6. USB gadget = RNDIS（configfs）
G=/sys/kernel/config/usb_gadget/g1
mkdir -p $G/strings/0x409
echo "MLK-SDR" > $G/strings/0x409/manufacturer
echo "MLK-L1-7020 AD9361" > $G/strings/0x409/product
echo rndis.$(cat /sys/class/net/eth0/address | tr -d : | cut -c1-10) > $G/UDC
#   主机侧将出现 RNDIS 网卡，分配同网段 IP 后即可 SSH/iio 远程
```

### 4.5 验证序列（每步过了再下一步）

```bash
# 0. 启动日志：驱动是否 probe 成功
dmesg | grep -iE "ad9361|cf-ad9361|axi-dmac|spi"
# 期望：ad9361-phy 出现；cf-ad9361-lpc / cf-ad9361-dds-core-lpc 出现

# 1. IIO 设备枚举
ls /sys/bus/iio/devices/
# 期望：phy0(ad9361-phy)、cf-ad9361-lpc、cf-ad9361-dds-core-lpc

# 2. 控制属性探查（调谐/增益）
iio_info -u phy0 | head
iio_attr -u phy0 in_voltage_rx1_freq_control_frequency

# 3. 裸采验证（数据面通不通）
iio_readdev -b 1024 -s 65536 cf-ad9361-lpc > /tmp/rx.bin
ls -l /tmp/rx.bin   # 应有 ~65536*4 字节（2R2T 4ch×16b）

# 4. ad9361-iiostream 流验证（gr-iio 的前置）
ad9361-iiostream --help    # ⚠ 核对参数
ad9361-iiostream -d /sys/bus/iio/devices/phy0 -l /sys/bus/iio/devices/cf-ad9361-lpc-trigger ... 
#   （确切参数以 --help 为准；能持续出数据即数据面 OK）

# 5.（方案 B/C）链路带宽实测
iperf3 -s        # 板子
iperf3 -c <板IP>  # 主机，看吞吐
```

> 出口判据：步骤 0~3 全过 = IIO 基线 OK（与总体架构文档 §6.5 一致）；步骤 4 过 = GNU Radio 数据桥梁就绪。

---

## 5. GNU Radio 侧

### 5.1 gr-iio 后端与 `ad9361-iiostream` 机制

- **gr-iio**（`github.com/gnuradio/gr-iio`）提供 `IIO Source` / `IIO Sink` 块（GRC 里可见），是 GNU Radio 接入 IIO 设备的标准后端。
- 对 AD9361，gr-iio 的实现是**拉起 `ad9361-iiostream` 子进程**，用管道收发 I/Q（而非直接读 IIO DMA buffer）。因此**目标板上必须预装 `ad9361-iiostream`**，且 gr-iio 的远程后端需能 SSH 到该工具所在环境。
- 调谐/增益：gr-iio 经 IIO 属性（`out_voltage_tx1_frequency_control_frequency` 等）控制，与 `ad9361-util` 同源。

### 5.2 安装

**方案 B/C（主机 PC，推荐）**：
```bash
# PyBOMBS（最省心）
sudo pybombs install gnuradio
# 或源码构建 gr-iio（需先装好 GNU Radio 开发环境）
git clone https://github.com/gnuradio/gr-iio.git
mkdir build && cd build
cmake .. -DCMAKE_INSTALL_PREFIX=/usr/local
make -j$(nproc) && sudo make install
# 主机还需装 libiio 客户端库（用于 iiod 远程）
sudo apt install libiio-tools   # 或从 ADI 源码装 libiio
```

**方案 A（Zynq 本机 ARM）**：
```bash
# 在 PetaLinux 交叉编译 GNU Radio（耗时较长，建议 Yocto overlay 或源码交叉编译）
# 关键：gr-iio 需能访问本地 IIO sysfs；ad9361-iiostream 同板运行
# ⚠ ARM 版 GNU Radio 性能有限，满载 61.44 MSPS 2R2T 的 DSP 负载需实测；
#   若 DSP 不足，回退方案 B（主机跑 GNU Radio，板子只跑 iiod+ad9361-iiostream）
```

### 5.3 连接配置

**方案 B（以太网远程，推荐全速率）**：
```
# 板子侧
iiod -r 0.0.0.0              # 监听网络 IIO
# 主机侧 GRC：IIO Source/Sink 的 device 参数填远程
#   IIOD_REMOTE=<板IP> 或 gr-iio 远程后端参数指向板子 sshd
```

**方案 C（USB RNDIS 远程，低速率）**：
```
# 板子 USB gadget=RNDIS 后，主机出现虚拟网卡，按网段配 IP
# gr-iio 远程后端参数同方案 B，只是 IIOD_REMOTE 指向 USB 虚拟网的板子 IP
# ⚠ 受 USB 2.0 带宽，采样率需压到 ≤5 MSPS（见 §6.2 带宽分析）
```

**方案 A（本机）**：
```
# gr-iio 本地后端，device 填本机 IIO 设备路径，无需远程
```

### 5.4 示例 GRC 流图（最简收发）

```
[IIO Source] ──▶ [FIR Filter] ──▶ [QTGUI Time Sink] / [FFT Sink]
     │
     └─(RX 增益/调谐属性)─

[IIO Sink] ◀── [Waveform Generator] ◀── [Number Source]
     │
     └─(TX 频率/增益属性)─
```
- `IIO Source`：device = AD9361，启用 RX1/RX2，采样率设 ≤ 链路上限。
- `IIO Sink`：device = AD9361，TX1/TX2。
- 调谐在 IIO Source/Sink 的属性里设（或外接 `ad9361-util` 命令行）。

### 5.5 `ad9361-iiostream` 关键参数（⚠ 需 `--help` 核对）

典型形态（参数名以目标板实测为准）：
```
ad9361-iiostream -d <phy_sysfs_path>        # ad9361-phy 控制设备
                 -l <rx1_buf> -L <rx2_buf>    # RX buffer (cf-ad9361-lpc)
                 -D <tx1_buf> -B <tx2_buf>    # TX buffer (cf-ad9361-dds-core-lpc)
                 -O <rx_rate> -R <tx_rate>    # 采样率
                 -f <rx_freq> -F <tx_freq>    # 调谐频率
                 -g <rx_gain> -G <tx_gain>    # 增益
                 ...
```
- gr-iio 内部会按你在 GRC 里填的参数拼出这条命令并拉起子进程；**你通常不需要手敲**，但理解它有助于排障。
- 排障：若 GRC 里 IIO Source 启动失败，先在板子上**手动跑通 `ad9361-iiostream`**，再查 gr-iio 拼出的参数。

---

## 6. USB 方案可行性分析（专章回应需求）

### 6.1 物理与带宽事实

| 项 | 数值 |
|---|---|
| AD9361↔Zynq 物理接口 | FMC（LVDS 数据 + SPI 控制），**非 USB** |
| Zynq-7000 USB 控制器 | USB 2.0 OTG（MIO28-39），**无 USB 3.0** |
| USB 2.0 理论/实际 | 480 Mbps / ~300 Mbps（~37 MB/s） |
| 2R2T 满载 61.44 MSPS 原始码率 | 61.44M × 8 B ≈ 492 MB/s ≈ 3.93 Gbps |
| 比值 | 满载需求 ≈ USB 2.0 实际带宽 × 13 |

结论：**USB 2.0 无法承载 2R2T 满载**。即使 1R1T，4 字节/采样，USB 2.0 实际 ~37 MB/s ≈ 9.25 MSPS 上限（考虑开销，实测约 ≤8 MSPS）。

### 6.2 USB 各采样率可行上限（理论估算，实测需打折）

| 模式 | 字节/采样 | USB 2.0 实际 ~37 MB/s 上限 | 建议安全上限 |
|---|---|---|---|
| 2R2T | 8 | ~4.6 MSPS | ≤5 MSPS |
| 1R1T | 4 | ~9.2 MSPS | ≤8 MSPS |

> AD9361 最低 ~615 kSPS，所以**低频控制/演示完全够用**；只是上不了满载。

### 6.3 方案 B（以太网）的带宽边界

千兆网理论 125 MB/s，实际 ~110 MB/s。2R2T 满载 492 MB/s **超过千兆网**——这意味着：
- 61.44 MSPS 2R2T **无法经单条千兆网完整回传**（与 USB 一样受链路带宽限制，只是网口比 USB 宽 3 倍）。
- 要全速率，**必须方案 A（GNU Radio 跑在 Zynq 上，数据不出门）**。
- 方案 B 适合 ≤10 MSPS 2R2T（80 MB/s，千兆网可承载）。

> 这是关键认知：**任何把 I/Q 数据搬出 Zynq 的方案（USB/以太网）都受链路带宽约束，只有"GNU Radio 在 Zynq 本机"才能突破链路上限**。若必须远程看全速率数据，需在 Zynq PL 内做下变频/抽取（DDC）后再传出。

### 6.4 USB gadget 实现要点（方案 C）

- 内核：`CONFIG_USB_GADGET` + `CONFIG_USB_CONFIGFS_RNDIS`（或 `CDC_ETHER`），见 §4.1。
- 设备树：`&usb0 { status="okay"; }`，configfs 自动建 gadget。
- init 脚本：见 §4.4 第 6 步（写 configfs，绑 UDC）。
- 主机：识别为 RNDIS 网卡 → 配同网段 IP → `IIOD_REMOTE=<板USB虚拟IP>` 跑 gr-iio。
- ⚠ RNDIS 在 Linux 主机需 `rndis_host` 驱动（通常 Ubuntu 自带）；Windows 主机需装 RNDIS 驱动。

### 6.5 USB 方案决策小结

```
需要全速率 61.44 MSPS 2R2T？
├─ 是 → 方案 A（GNU Radio 在 Zynq 本机，数据不出门）   ← 唯一突破链路带宽的方式
└─ 否（≤5 MSPS）→ 
   ├─ 主机有网口 → 方案 B（千兆网，ADI 官方推荐）
   └─ 主机只有 USB → 方案 C（USB RNDIS）
```

---

## 7. 实施路线图（GNU Radio 专项）

> 前置：阶段一 Vivado、阶段二 no-OS、阶段三 Linux 基线（IIO 跑通）均已完成（见总体架构文档 §3~§6）。本路线图从"IIO 基线 OK"开始。

| 阶段 | 目标 | 关键动作 | 出口判据 |
|---|---|---|---|
| **G1** | IIO 基线确认 | 复核 §4.5 步骤 0~3；`iio_info` 见 `ad9361-phy` + `cf-ad9361-*`；裸采取到数据 | `dmesg` 无报错，rx.bin 非空 |
| **G2** | `ad9361-iiostream` 跑通 | 板子上手动 `ad9361-iiostream` 出持续数据流；`ad9361-util` 调谐/增益生效 | 持续出 I/Q，频率/增益属性可读写 |
| **G3** | GNU Radio 集成（方案 B 主机+以太网） | 主机装 gr-iio；GRC 拉 `IIO Source`；远程连板子 | GRC 频谱/时域有信号，可调谐 |
| **G4** | USB 链路验证（可选，方案 C） | 内核加 USB gadget；init 脚本起 RNDIS；主机 gr-iio 走 USB | USB 虚拟网通，低速率流图跑通 |
| **G5** | 性能/形态优化 | 全速率→方案 A（Zynq 跑 GNU Radio）；远程→PL 内 DDC 抽取后传出；固化启动脚本 | 满足目标采样率与 DSP 负载 |

---

## 8. 风险与勘误（GNU Radio 专项）

| # | 事项 | 影响 | 对策 |
|---|---|---|---|
| 1 | **USB 误解** | 误以为 AD9361 是 USB SDR | 按 §1.2/§6 纠正架构理解；全速率走方案 A，远程走网口 |
| 2 | ⚠ USB 2.0 带宽 | 方案 C 上不了满载 | 采样率压 ≤5 MSPS 2R2T；全速率改方案 A |
| 3 | ⚠ 千兆网带宽 | 方案 B 61.44 MSPS 2R2T 传不动 | 全速率必须方案 A；或 PL 内 DDC 抽取 |
| 4 | ⚠ `ad9361-iiostream` 参数/路径 | gr-iio 拼参失败 | 板子手动先跑通，再查 gr-iio 拼参（§5.5） |
| 5 | ⚠ Y21 子卡上电 | AD9361 无反应 | bit 加载后置 Y21=1（集成笔记）；否则 IIO 无设备 |
| 6 | ⚠ VADJ 跳线 J2 | 模拟电源异常 | 必须 2.5V（集成笔记 §2） |
| 7 | ⚠ DATA_CLK=4×fs（2R2T） | LVDS 时序错 | 61.44 MSPS 时 DATA_CLK=245.76 MHz（UG-570） |
| 8 | 版本配对 | 驱动/DTS/bit 不一致 | 五件套锁定 2021_R2（总体架构文档 §1.4） |
| 9 | ⚠ Zynq 本机 GNU Radio 性能 | 方案 A DSP 不足 | 先测；不足则回退方案 B + PL 内 DDC |

---

## 9. 文档与目录规划

```
SDR/zynq/
├── AD9361_SDR收发机总体架构设计.md      # 顶层设计（含 §6 Linux 基线）
├── GNU_Radio_AD9361_软件环境设计方案.md  # 本文（GNU Radio 集成专项）
├── dts-reference/                      # ADI 参考设备树（已核实）
├── petalinux/mlk_sdr/                  # PetaLinux 工程（见总体架构文档 §6.4）
├── docs/gnuradio/                      # G1~G5 阶段实测留痕
└── .research/                          # 在线核实的驱动源码等（临时）
```

---

## 10. 关键事实核实记录（2026-10-31）

| 事实 | 来源 |
|---|---|
| AD9361 驱动为 SPI 客户端驱动，注册为 `ad9361-phy`，无 IIO DMA buffer（流数据不在此处） | `analogdevicesinc/linux` 分支 `2021_R2`，`drivers/iio/adc/ad9361.c`（在线取回源码，已核对 `ad9361_probe`/`module_spi_driver`/`MODULE_DEVICE_TABLE(spi, ad9361_id)`） |
| 设备树 `ad9361-phy@0 { compatible="adi,ad9361"; ... }` 挂 `&fmc_spi`，含 40MHz `ad9361_clkin`、GPIO 98~102、LVDS 时延等 `adi,*` 属性 | 本地 `dts-reference/adi-fmcomms2.dtsi` + `zynq-zc702-adv7511-ad9361-fmcomms2-3.dts`（ADI 内核 `2021_R2`，与总体架构文档 §6.3 一致） |
| PL 数据面 IP：`adi,axi-dmac-1.00.a`（IRQ 57/56）、`adi,axi-ad9361-6.00.a`、`adi,axi-ad9361-dds-6.00.a` | 同上 DTS `fpga_axi` 节点 |
| `cf-ad9361-lpc`/`cf-ad9361-dds-core-lpc` 为流数据 buffer 设备（裸采验证 `iio_readdev ... cf-ad9361-lpc`） | 总体架构文档 §6.5 |
| 2R2T 满载 61.44 MSPS 原始码率 ≈ 492 MB/s ≈ 3.93 Gbps；Zynq USB 为 USB 2.0（480 Mbps） | AD9361 数据位宽（12bit→PL 16bit×4ch）+ USB 2.0 规格 |
| gr-iio 对 AD9361 经 `ad9361-iiostream` 子进程桥接 IIO buffer↔管道 | ADI FMCOMMS3 + GNU Radio 公开架构（⚠ 参数以目标板 `--help` 为准） |
| MLK PetaLinux 设备树为"最小覆盖"模式：PS 外设全在 XSA 自动生成的 `system-conf.dtsi`，`system-user.dtsi` 只小覆盖；PL 外设挂 `amba_pl` | 本地 `V22/03_soc_demo/3-4_ex_soc_linux/04_ex_linux_petalinux_L1_7020.zip` Chapter 6/7 `system-user.dtsi`（本板 L1-7020 官方工程）+ 米联客 PetaLinux 手册 PDF page 44/57/71 |
| 7015FA.tcl PS 预设中 **SPI0/GPIO/I2C/FCLK0 全部禁用**（`EN_SPI0=0`/`GPIO_PERIPHERAL_ENABLE=0`/`FCLK_CLK0_BUF=FALSE`），AD9361 移植须启用 SPI0-EMIO + GPIO-EMIO(64bit) + FCLK0(100MHz)；ENET0/SD0/QSPI/UART1 已启用 | 本地 `V22/03_soc_demo/3-2_ex_soc_sdk/01_start_soc/soc_prj/uisrc/06_doc/7015FA.tcl`（2026-11-01 逐项核实） |
| 设备树移植=两层：①改 PS7 配置让 system-conf.dtsi 含 spi0/gpio0/clkc ②在 system-user.dtsi 叠加 AD9361 PL IP（rx_dma/tx_dma/cf_ad9361）+ ad9361-phy 节点（MLK 基线 XSA 不含，须手抄 ADI 蓝本） | 综合 §4.2 各来源 |
| USB PHY 节点需补 `ulpi-phy@e0002000`，`&usb0` 设 `dr_mode`/`usb-phy`（手册例程用 host，gadget 须改 peripheral） | 米联客 PetaLinux 手册 PDF page 71 |
| 版本五件套锁定 2021_R2 | 总体架构文档 §1.4（2026-10-23 已核实） |

> 说明：在线核实受网络限制，WebSearch/WebFetch 主通道不通，改用 `raw.githubusercontent.com` 直取 ADI 驱动源码与设备树（github API 分支列表已核实 `2021_R2` 存在）。设备树移植手法（§4.2）基于本地 V22 的 MLK 官方 PetaLinux 例程 + PetaLinux 手册 + 7015FA.tcl 实证（2026-11-01 本地核实，非在线）。gr-iio/`ad9361-iiostream` 细节因网络超时未能取回源码，按其既有公开架构描述，并标注 ⚠ 实测核对项。

---

## 11. 参考资料

- ADI Linux（分支 `2021_R2`）：<https://github.com/analogdevicesinc/linux> —— 驱动 `drivers/iio/adc/ad9361.c`、工具 `tools/iio/ad9361-iiostream.c`/`ad9361-util.c`
- gr-iio（GNU Radio IIO 后端）：<https://github.com/gnuradio/gr-iio>
- libiio / iiod：<https://github.com/analogdevicesinc/libiio>
- ADI FMCOMMS3 用户指南：<https://wiki.analog.com/resources/eval/user-guides/ad-fmcomms3-ebz>
- GNU Radio 官方：<https://www.gnuradio.org/>
- 本地（设备树移植实证）：`V22/03_soc_demo/3-4_ex_soc_linux/04_ex_linux_petalinux_L1_7020.zip`（MLK PetaLinux 例程，Chapter 6/7 `system-user.dtsi`）、`V22/.../ebook/3-4-04...petalinux使用手册.pdf`、`V22/03_soc_demo/3-2_ex_soc_sdk/01_start_soc/soc_prj/uisrc/06_doc/7015FA.tcl`、`dts-reference/`（ADI 参考设备树）、`AD9361_SDR收发机总体架构设计.md` §6、`FMCOMMS3_AD9361_与_MLK-L1-7020_Vivado集成笔记.md`
