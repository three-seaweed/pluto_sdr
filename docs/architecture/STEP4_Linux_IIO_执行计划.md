# STEP 4 Linux/IIO 执行计划（JTAG 先行 + SD 常驻）

> 版本 v1.0（2026-11-26）
> 本文是《AD9361_ADI迁移实施计划.md》STEP 4 的展开执行计划，落地
> 《AD9361_SDR收发机总体架构设计.md》§6（Linux 基线）与
> 《GNU_Radio_AD9361_软件环境设计方案.md》G1–G2 的前半程。
> 收官点：**G1 IIO 基线**（SD/JTAG 启动 Linux + iio_info 三设备 + 裸采频谱对照 L6b）。
>
> 修订原则（2026-11-26 用户确认）：
> 1. **不造轮子**——ADI 驱动、ADI 设备树原件、ADI IP、ADI 工具全盘复用，MLK 侧只写最小胶水；
> 2. PetaLinux **只识别不安装**，识别不到即终止反馈；
> 3. **JTAG 启动是正式备选路径**（不是"等 SD 卡"），首次上板即走 JTAG，PASS 后再落 SD 常驻。

## 0. 版本与环境（五件套锁定 2021_R2 / 2021.2）

| 组件 | 版本 | 状态 |
|---|---|---|
| Vivado / Vitis | 2021.2（C:\Xilinx） | 已装，裸机阶段全程使用 |
| ADI HDL | hdl_2021_r2 | 已建 MLK 工程（PL 不动） |
| ADI no-OS | 2021_R2 | 裸机已完成使命 |
| **ADI Linux** | 2021_R2（analogdevicesinc/linux） | 本计划 S1 clone |
| **PetaLinux** | **2021.2** | **已确认安装：WSL2 Ubuntu-20.04.6 `/opt/petalinux/2021.2`（2026-11-26 实测，settings.sh 导出 PETALINUX_VER=2021.2）** |

构建宿主：WSL2 `Ubuntu-20.04` 发行版（用户 spga）。产物拷回 Windows 写 SD；JTAG/UART 全程在 Windows 侧（现有 toolbin/xsct + COM9 手艺不变）。

**构建环境注意事项（2026-11-26 实测）：**
1. **工程放 WSL 原生文件系统，不放 /mnt/c**——bitbake 在 NTFS(9p) 上有 symlink/性能问题。实际落位：工程 `~/sdr/mlk_sdr`、ADI 内核 `~/sdr/linux`、meta-adi `~/sdr/meta-adi`（Windows 侧内核克隆会因文件名长度/特殊字符 checkout 失败，已实测）。
2. **WSL→GitHub 必须走 Windows 代理**——Windows 侧 Clash 在 `127.0.0.1:7897`（Allow LAN），WSL 经 NAT 网关可达：`export http_proxy=http://<网关IP>:7897 https_proxy=http://<网关IP>:7897`（网关 IP=`ip route show default` 取，每次重启会变；2026-11-26 时为 172.28.48.1；WSL 内已 `git config --global http.proxy` 同址）。不走代理时 bitbake 解析 AUTOREV 直接失败。
3. WSL 内存 15G/磁盘 920G，满足构建要求。

## 1. "不造轮子"清单：ADI 原件 ↔ MLK 差量

已逐行核对 `_ref/dts-reference/` 五文件（2021_R2 蓝本）后的复用映射：

| 层 | ADI 原件（直接用） | MLK 差量（唯一要做的） |
|---|---|---|
| PL 位流 | `system_top_l4_nodbg.bit`（裸机 L6b 验证过的同一块 bit） | **零改动** |
| 内核驱动 | ADI linux 树内置 ad9361 / cf_axi_adc / axi-dmac | 只确认 config 打开 |
| SDR 设备树主体 | `adi-fmcomms2.dtsi`（整个 ad9361-phy ~240 行，板卡无关）→ 原样复制 | **零改动** |
| 数据面节点 | rx_dma/tx_dma/cf-ad9361-lpc/dds 四节点（顶层 dts ~60 行，地址/IRQ 与 MLK 工程一致）→ 原样复制 | **零改动** |
| GPIO 覆盖 | en_agc/sync/reset/enable/txnrx = gpio0 98–102（蓝本原样；与裸机 RESETB=EMIO pin100 实测一致） | **零改动** |
| 板级 PS 设备树 | — | **由 PetaLinux DTG 从 XSA 自动生成**（MLK BD 已启用 SPI0-EMIO/GPIO-EMIO/FCLK0=100MHz，L3–L6b 验证） |
| 胶水 | meta-adi-xilinx 的 KERNEL_DTB 组装机制（system-top = MLK dts + pl.dtsi + delete-nodes + user 扩展） | 内核树两个 MLK dts 文件 + 工程侧 KERNEL_DTB/pl-delete-nodes 两行配置（见 §3 S4） |
| rootfs 工具 | libiio / iiod / iio 工具（PetaLinux 自带 recipe，缺则加 ADI 官方 meta-adi layer） | 勾选 |

**蓝本裁剪项（MLK 硬件本就没有，删比抄安全）**：adv7511 HDMI 全家（`zynq-zc702-adv7511.dtsi` 的 iic-mux/HDMI/SPDIF）、`lo_pll0_*_adf4351`（FMCOMMS3 无外部 LO，converter dtsi 是 PMOD 配件）、zc702 板载 LED/按键、**ad7291@2f / eeprom@50 不挂**（蓝本挂在 pca9548 mux 通道下，MLK 底板无此 mux 且 I2C 全地址 TXABRT 为裸机遗留，不阻塞数据/控制面）。保留 `axi_sysid`（L3 曾读到 0x00010161；地址执行时对照 MLK xparameters.h 核对）。

## 2. 启动路径决策：JTAG 先行，SD 常驻

**SD 卡不是必须的**。三条路径按启用顺序：

| 路径 | 机制 | 定位 |
|---|---|---|
| **① JTAG 引导（首选上板）** | 板 boot 模式拨 JTAG；xsct 黄金流程下载 u-boot.elf → u-boot 串口 prompt → `dow` image.ub 进 DDR → `bootm` 启动；rootfs 用 **INITRAMFS**（全部进内存） | 与现有黄金流程完全同构（fpga→ps7_init→ps7_post_config→dow elf→con，仅 elf 换成 u-boot.elf）；复用已验证的 `scripts/ps7_init_mlk.tcl`（含坑 8 的 ps7_post_config）；零介质依赖，把 u-boot/内核问题与 SD 介质问题解耦 |
| **② SD 卡常驻** | BOOT.BIN(fsbl+bit+u-boot) + boot.scr + image.ub + rootfs.ext4；boot 模式拨 SD | JTAG PASS 后落地；ADI 官方 zc702 快速启动同款形态；制作流程参照米联客例程 Chapter 2 |
| ③ TFTP+NFS | u-boot 经以太网取内核/挂 NFS root | PHY 验证后的日常开发形态（PHY 型号未核实，后置） |
| ④ QSPI 固化 | BOOT.BIN 烧 W25Q128 | 量产形态，后置 |

JTAG 引导操作序列（S7 细化）：

```
# Windows 侧 xsct（现有黄金流程同构）
connect; jtag targets 1; (TCK 5MHz 准则不变); rst
fpga -file hdl/.../system_top_l4_nodbg.bit
source scripts/ps7_init_mlk.tcl; ps7_init; ps7_post_config
dow petalinux/mlk_sdr/images/linux/u-boot.elf
con    # → UART COM9 出现 u-boot prompt（JTAG bootmode 下自动启动失败即停 prompt）
# 装载内核 FIT
stop; dow -data petalinux/mlk_sdr/images/linux/image.ub 0x10000000; con
# u-boot 串口：bootm 0x10000000   → Linux 起，rootfs=INITRAMFS
```

## 3. 分步执行与出口判据

### S0 PetaLinux 识别 —— **PASS（2026-11-26）**
`/opt/petalinux/2021.2` 存在，`PETALINUX_VER=2021.2`。硬停条款：识别不到 → 终止反馈，不安装。

### S1 ADI 内核就位
`git clone --depth 1 -b 2021_R2 https://github.com/analogdevicesinc/linux.git → zynq/linux/`
判据：树内存在 `arch/arm/boot/dts/zynq-zc702-adv7511-ad9361-fmcomms2-3.dts` 与 `drivers/iio/adc/ad9361.c`。

### S2 PetaLinux 工程
```
wsl -d Ubuntu-20.04
source /opt/petalinux/2021.2/settings.sh
cd /mnt/c/Users/me/seme5/SDR/zynq/petalinux
petalinux-create --type project --template zynq --name mlk_sdr
cd mlk_sdr
petalinux-config --get-hw-description=../../hdl/projects/fmcomms2/mlk_l1_7020/fmcomms2_mlk7020.sdk
# Image Packaging → Root filesystem type = INITRAMFS（JTAG 主线）；启动介质后续 SD 再改
```
检查项：① 生成的 system-conf.dtsi 含 uart1/gem0/sdhci0/**spi0/gpio0(clkc FCLK0)**（SPI0-EMIO/GPIO-EMIO 在 XSA 里，应自动出现；缺失则说明 DTG 没吃到 PS 配置，需回查 XSA）；② pl.dtsi 对 ADI IP（axi_ad9361/axi_dmac 不在 Xilinx DTG 知识库）产生的节点——若与手填节点冲突，system-user.dtsi 里 delete-node/覆盖。

### S3 换 ADI external kernel
```
petalinux-config → Linux Components Selection → kernel → external
External source = /mnt/c/Users/me/seme5/SDR/zynq/linux
petalinux-config -c kernel   # 确认 CONFIG_AD9361 / CONFIG_CF_AXI_ADC / CONFIG_AXI_DMAC / CONFIG_SPI_XILINX / CONFIG_XILINX_XPS_GPIO 已启用
```
判据：build 内核产物含 ad9361 驱动（编译日志/`zImage` 内可见，或 menuconfig 无红）。

### S4 设备树（实际执行采用 ADI 官方 KERNEL_DTB 流程，2026-11-26 修订）
> 修订原因：引入 meta-adi-xilinx 层（libiio 依赖）后，其 device-tree bbappend **强制**接管
> 设备树组装——system-top.dts = 内核树中 KERNEL_DTB 指定的 dts + DTG pl.dtsi 叠加 +
> pl-delete-nodes 去重 + system-user.dtsi 尾部追加，system-conf.dtsi 截断为 chosen。
> 这正是 ADI 官方 PetaLinux 集成方式（README "Building with Petalinux"），比原 glue 方案更贴"不造轮子"。

实际产物（三件）：
1. **内核树新增 `arch/arm/boot/dts/zynq-mlkl1-7020.dtsi`**（MLK 板级 PS：memory/uart1/
   gem0/sdhci0/spi0-EMIO/fpga_axi 容器/axi_sysid/fmc_i2c 挂名节点——结构照 ADI 载板板级 dtsi，
   数值全部来自 MLK 工程 BD/XSA 实测事实）；
2. **内核树新增 `arch/arm/boot/dts/zynq-mlkl1-7020-ad9361-fmcomms3.dts`**（顶层：照抄 ADI
   zc702 顶层结构——#define fmc_spi spi0 + 四数据面节点 + include adi-fmcomms2.dtsi +
   GPIO 98–102；**唯一数值差异：DMA clocks=<&clkc 15>（fclk0）**，因 MLK BD 实测
   sys_cpu_clk=FCLK_CLK0，蓝本的 clkc16=fclk1 是 zc702 布线；已用内核 dtc 编译验证，
   反编译确认 10 个关键节点齐全）；
3. **工程侧**：`petalinuxbsp.conf` 设 `KERNEL_DTB="zynq-mlkl1-7020-ad9361-fmcomms3"`；
   `files/pl-delete-nodes-zynq-mlkl1-7020-ad9361-fmcomms3.dtsi`（/delete-node/ 掉 DTG 从
   XSA 生成的重复 PL 节点：axi_ad9361/adc_dma/dac_dma/axi_iic_main/axi_sysid_0/misc_clk_*，
   标签以首建 pl.dtsi 实际为准修正）；system-user.dtsi 退化为空扩展点。

内核配置无需手动播种：meta-adi-xilinx 的 kernel bbappend 直接把 KBUILD_DEFCONFIG 指到
`zynq_xcomm_adv7511_defconfig`（CONFIG_KERNEL_ALL_ADI_DRIVERS 总开关），实测内核 .config
含 AD9361/CF_AXI_ADC/AXI_DMAC/SPI_XILINX/GPIO_ZYNQ 全部 =y。
判据：内核树 `make ARCH=arm zynq-mlkl1-7020-ad9361-fmcomms3.dtb` 零警告通过（已达成）。

### S5 rootfs
`petalinux-config -c rootfs` 勾选：libiio、iiod、iio 工具（iio_info/iio_readdev）、openssh、iperf3、python3；文件系统工具（e2fsprogs，SD 烧写备用）。
PetaLinux 2021.2 若无 libiio recipe → 加 ADI 官方 `meta-adi` layer（analogdevicesinc/meta-adi）。
判据：镜像里有 `/usr/bin/iio_info`。

### S6 构建与打包
```
petalinux-build                    # 首次 1–2h 机器时间
# JTAG 路线产物：images/linux/{u-boot.elf, image.ub, ps7_init? 不需要——用 scripts/ps7_init_mlk.tcl}
petalinux-package --boot --fsbl images/linux/zynq_fsbl.elf --fpga <nodbg bit> --u-boot --force   # SD 路线
```
判据：`images/linux/` 出 u-boot.elf + image.ub（+ BOOT.BIN）。FSBL 由 XSA 重新生成（电平移位器使能自动含，裸机坑 8 闭环）。

### S7 上板（JTAG 先行）—— **PASS（2026-11-26，含关键修复）**
按 §2 路径①执行。**首跑排障**：下载链全成功但串口零输出——JTAG 读 PC 落在 u-boot `hang()`（fdtdec_setup 失败），根因是 OF_SEPARATE 构建下 **u-boot.elf 不含 DTB**；改下载 **u-boot-dtb.elf**（内嵌 25KB FDT）后一次通过。教训已固化进 `run_step4_boot.tcl` 注释与 G1 报告。次要坑：xsct 异常退出后 hw_server 残留抢 JTAG-SMT2 → 每次 xsct 前 taskkill。
判据实测：UART COM9：u-boot prompt → `bootm`（boot 自动化已加 `setenv bootargs ... root=/dev/ram0`，防 u-boot 环境变量把 root 指到 SD）→ 内核启动 → INITRAMFS rootfs（主机名 mlk_sdr）；`dmesg`：ad9361 probe / cf-ad9361-lpc / dds-core 全 PASS；axi_sysid 读到 [fmcomms2] on [mlk7020] hdl_2021_r2。
S7b（SD 常驻）待办：BOOT.BIN/boot.scr/image.ub/rootfs.ext4 已在 test_ws/boot_files/。

### S8 = G1 验收 —— **PASS（2026-11-26，RX-only WiFi 测试）**
| 步骤 | 命令 | 判据 |
|---|---|---|
| 设备枚举 | `iio_info` | ad9361-phy + cf-ad9361-lpc + cf-ad9361-dds-core-lpc 三设备齐全 |
| 复刻 L6a 配置 | `iio_attr` 设 rx LO=2.4GHz、MGC、gain=40dB | 属性读写生效 |
| 裸采 | `iio_readdev -b 1024 -s 65536 cf-ad9361-lpc > rx.bin` | 文件 ~512KB（2R2T 4ch×16b），持续可采 |
| **金标准对照** | rx.bin 拷回 PC → FFT（复用 `test_ws/l5_fft*.py` 链路，加 bin 格式适配） | 本底形状与 L6a 一致；2.4G ISM 能量墩复现 L6b 结论；无宽带噪声（FCLK 教训类故障不复现） |
| 留痕 | `test_ws/STEP4_G1_IIO基线报告.md` | 主计划里程碑打勾 |

## 4. 风险与预案

| # | 风险 | 预案 |
|---|---|---|
| 1 | PetaLinux 识别失败 | **终止 + 反馈**（不安装）——本轮已排除 |
| 2 | DTG 为 ADI IP 生成冲突/占位节点 | system-user.dtsi delete-node 或按地址覆盖 |
| 3 | axi_sysid 实际地址 ≠ zc702 蓝本 0x45000000 | 对照 MLK 工程 xparameters.h 逐项核对后再抄 |
| 4 | 以太网 PHY 型号未知 | JTAG/INITRAMFS 主线不依赖网口；PHY 验证后置到 SD 阶段 |
| 5 | TX 数字调谐遗留问题（no-OS skip_mode=1）在内核驱动的表现 | probe 日志对照 no-OS；必要时用 DT 属性 `adi,digital-interface-tune-skip-mode`（蓝本 ad9361 节点已含该字段，可改 1） |
| 6 | INITRAMFS 体积 → JTAG 下载慢 | 精简包集合；FT232H 5MHz 分钟级可接受 |
| 7 | WSL2 构建 I/O 慢 / 磁盘不足 | 工程放 /mnt/c 但构建慢的话可迁 WSL 原生目录后产物拷回 |
| 8 | u-boot JTAG bootmode 行为差异（自动倒计时） | prompt 倒计时内 Ctrl+C 打断；或设置 bootdelay=0 后再 dow |

## 5. 目录与留痕

```
SDR/zynq/
├── STEP4_Linux_IIO_执行计划.md      # 本文
├── scripts/ps7_init_mlk.tcl         # JTAG 引导复用（已验证）
└── test_ws/STEP4_*.md               # 阶段留痕（S7/S8 报告）

WSL2 ~/sdr/（构建工作区，不进 git）
├── linux/                           # ADI 内核 2021_R2 浅克隆（S1）
├── mlk_sdr/                         # PetaLinux 工程（S2–S6）
└── meta-adi/                        # meta-adi-core + meta-adi-xilinx（S5）
```

每阶段出口判据实测留痕；G1 通过后主计划里程碑区打勾，G2（ad9361-iiostream）/G3（GNU Radio）按《GNU_Radio…设计方案》路线另起。
