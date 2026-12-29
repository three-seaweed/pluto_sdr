# AD9361 项目 ADI 开源流程迁移实施计划

> 版本 v1.0（2026-11-19）
> 前提：R556 已实测 0.0Ω（400Ω挡）；J2 VADJ 已按 2.5V 档设置（用户确认）；
> FMC 电源与 FT232H 判定无问题（FT232H 由 STEP1 的 JTAG 体检间接最终检验）。
> 决策：**停止手搓 stage3 流程**，整体迁移到 ADI 官方 hhdl + no-OS 2021_R2。
> stage3 的 test_ws 归档保留：xsdb.bat 调用方式、toolbin wrapper、uart_capture.ps1 复用。

## 0. 版本锁定（五件套，不可混搭）

| 组件 | 版本 |
|---|---|
| Vivado / Vitis | 2021.2（已装 C:\Xilinx） |
| ADI HDL | hdl 2021_r2（github.com/analogdevicesinc/hhdl 不含旧库时用 analogdevicesinc/hdl） |
| ADI no-OS | 2021_R2 分支 |
| ADI Linux | 2021_R2 分支（后续 Linux 阶段用） |
| PetaLinux | 2021.2 |

## STEP 1 —— JTAG/调试链体检（半天，一次通过则直接进 STEP2）

目的：把「con 后 AP 退化、只能断电重启」从工作约束变成已归因或已排除的问题。

1.1 准备一个最小参照工程：
- 直接复用 **stage2 的已跑通工程**（PS7-only，UART 已验证有输出）作为基准 bit + elf；
- 若 stage2 elf 不可用，则编一个 hello+while(1)（Vitis 标准 Hello World 模板）。

1.2 基准循环测试（xsdb 脚本，用 xsdb.bat + 干净环境，照 STAGE3_HANDOFF §7 命令）：
```
rst -system
fpga <stage2.bit>          # 或无 bit 一轮作对照
ps7_init（若用 stage2 的 ps7_init 脚本）
dow <elf>
bpadd -addr &main          # 断点验证 main 到达
con; sleep 2; stop
rrd pc                     # 正确命令是 rrd/rwr，不是 reg
# 循环 ×20，不做断电重启，记录从第几次开始出现 APB AP transaction error
```

1.3 三变量分离（每轮 ~10 次循环）：
| 轮 | bit | 目的 |
|---|---|---|
| A | 无 bit | 纯 JTAG 链稳定性（FT232H 最终检验） |
| B | stage2 bit | PS7-only 正常参照 |
| C | stage3 bit | 复现退化，定位是否 bit 内容有害 |

判据：
- 轮 A/B 20 次不退化 → 链路健康；若轮 C 退化 → stage3 BD 有害（反正废弃，不追查）；
- 轮 A 就退化 → JTAG 链真有问题（换线/换 USB 口/换适配器），必须先解决；
- 顺带记录：ps7_init 时长是否仍是 15–20 分钟（健康量级应为分钟级以内）。

1.4 修正 STAGE3_HANDOFF 的两处误导记录（供后续排障不被带偏）：
- `reg` 不可用 → 实为命令错误，正确命令 `rrd`/`rwr`/`bpadd`；
- 「mwr 写外设不生效」是 AP 退化期症状，不是规律。

## STEP 2 —— PL 侧：hhdl fmcomms2 工程移植（1–2 天机器时间为主）

2.1 取代码：
```bash
cd /mnt/c/Users/me/seme5/SDR/zynq
git clone -b 2021_r2 https://github.com/analogdevicesinc/hhdl.git
# 若 hhdl 2021_r2 不含 fmcomms2（目录为 projects/fmcomms2），改用：
# git clone -b hdl_2021_r2 https://github.com/analogdevicesinc/hdl.git
```

2.2 构建基线（先原样构建 zc702 目标，验证工具链/依赖没问题）：
```bash
cd hhdl/projects/fmcomms2/zc702
make    # Vivado 2021.2；WSL 下调用 vivado.bat 需类似 xsdb.bat 的干净环境手法
```
- 产物：system_top.bit + system_top.xsa（后续 no-OS 与设备树都从它取地址/中断）。

2.3 移植到 MLK-L1-7020（本项目唯一真正的自研内容）：
- 复制 zc702 目标目录为 `mlk_l1_7020`；
- 替换 XDC 为《FMCOMMS3_AD9361_与_MLK-L1-7020_Vivado集成笔记.md》§4.4 的完整约束（16 对 LVDS_25 + LVCMOS25 控制/SPI + bank13/33 的 I2C/PRSNT/Y21）；
- 器件改 `xc7z020clg484-1`；PS 预设对照 7015FA.tcl 按需启用 SPI0-EMIO / GPIO-EMIO / FCLK0（同 GNU_Radio 方案 §4.2.1 清单）；
- 注意 zc702 蓝本里非 FMC 的板级外设（LED/HDMI 等）删除或留空，Y21 (fmc_pg_c2m) 必须在 system_top 里置 1；
- 编译过 + 无 DRC 错误即出口判据（时序留给 ADI 蓝本默认）。

## STEP 3 —— PS 侧：no-OS fmcomms2 移植（1 天）

3.1 取代码：
```bash
git clone -b 2021_R2 https://github.com/analogdevicesinc/no-OS.git
cd no-OS/projects/fmcomms2
```

3.2 以 zc702 平台为模板建 `mlk_l1_7020` 平台头文件，改动仅限：
- UART：MIO 48/49、115200（stage2 已验证的引脚，与 stage3 相同）；
- 时钟/DDR：对照 7015FA.tcl 已启用项；
- XSA 指向 STEP2 产物。

3.3 用 Vitis 2021.2 + toolbin wrapper（照 STAGE3_HANDOFF §3.1 手法）构建 elf。

3.4 分层验证（出口判据，套集成笔记 §6.5）：
| 层 | 验证 | 判据 |
|---|---|---|
| L2 上电 | 烧 bit + elf，Y21=1 | 12V 电流明显增大；no-OS 的 I2C 扫到 0x20/0x50；AD7291 读回 1.8/1.3A/1.3B≈正常、VDD_INTERFACE≈2.5V（顺带电学闭环 VADJ 实测） |
| L3 控制 | no-OS 自带流程 | `ad9361_setup()` 无报错、PLL 锁定、校准通过（stage3 手写的 I2C/SPI/电压遥测全部被其覆盖） |
| L4 数据 | ILA | data_clk(M19/M20)=4×fs 有时钟；rx_frame 有波形 |
| L5 端到端 | SMA 自环 J112→J110 | TX 单音 → RX 抓数 → FFT 同频清晰；再验 TX2A→RX2A |

## STEP 4 —— Linux/IIO（执行计划已展开 → 见《STEP4_Linux_IIO_执行计划.md》）

IIO 基线（G1）收官点按新计划执行：JTAG 引导先行（INITRAMFS）→ SD 常驻；
设备树 = ADI 原件（adi-fmcomms2.dtsi + 蓝本四节点）+ PetaLinux DTG 板级 + ~100 行胶水；
PetaLinux 2021.2 已确认在 WSL2 Ubuntu-20.04 `/opt/petalinux/2021.2`（2026-11-26 实测）。
G2（ad9361-iiostream）→ G3（gr-iio）仍按《GNU_Radio_AD9361_软件环境设计方案.md》G1–G5。

## 排障优先级（L3 失败时）

1. Y21 是否拉高（12V 电流/AD7291）→ 2. VADJ 实测值 → 3. SPI 写读回（no-OS 自带校验）→ 4. 引脚映射（XDC）→ 5. 40MHz 晶振起振（CLK_OUT 波形）。

## 里程碑

- [x] STEP1 JTAG 体检报告（三变量结论）→ test_ws/STEP1_JTAG体检报告.md
- [x] STEP2 zc702 基线 bit 构建成功（2026-11-19；需先预编译 15 个库 IP 的 component.xml；Vivado 必须以完整权限运行——DSH 沙箱会静默破坏其工程模式解析）
- [x] STEP2 MLK 移植 bit 构建成功（2026-11-19 15:05，timing slack +8.416ns；工程 hdl/projects/fmcomms2/mlk_l1_7020/）
- [x] STEP3 no-OS ad9361.elf 构建成功（2026-11-19 15:49，text 199KB / bss 1.2MB @ DDR；no-OS/projects/ad9361/build/ad9361.elf）
- [x] STEP3 上板 L3：**ad9361_init 完整跑通（2026-11-20 13:20）**——"AD936x Rev 2 successfully initialized"、cf-ad9361-lpc 与 dds-core 均初始化、122.88MHz 运行。两个修复：① ps7_post_config()（电平移位器，见坑 8）；② digital_interface_tune_skip_mode=1 跳过 TX 数字调谐（见坑 10）。
10. **TX 数字调谐失败（遗留观察项）**：RX 调谐通过、TX 调谐 32 组延迟全失败（引脚映射与 ADI ZED 官方逐位一致，非接线错误）。已用 `digital_interface_tune_skip_mode=1` 跳过（官方合法模式，FB_CLK 由 ODDR 保证相位），系统整体跑通。TX 数据通路待 L4/L5 用 BIST tone + 回环实测验证；若实测 TX 异常，再回头查 FB_CLK/TX_FRAME 信号质量。
- [x] L4 ILA 验证（DATA_CLK/RX 数据时钟）——**2026-11-21 完成（test_ws/L4_ILA报告.md）**：rx_clk 域 ILA 即时触发成功（DATA_CLK 活着）；rx_frame `0,3,3,0` 四拍标准 LVDS 帧模式（0x0/0x3 各 512，无异常拍）；6 Lane×D/D_1 共 12 位翻转率≈50% 无粘滞。注意：ILA 位流下 RX 数字调谐 32 组 FAIL（ILA 插入副作用，非板级故障，正式运行用 nodbg 位流）。同时固化 JTAG 准则：TCK 先 `jtag targets 1` 再降 5MHz 并回读（修好滴流根因，ps7_init 455s→54s）、每会话前重启 hw_server、采用 ADI 官方 upload.tcl 顺序。
- [x] L5 自环单音 FFT（金标准）——**2026-11-22 完成（test_ws/L5_TX排查报告.md）：TX 数据通路 PASS**。历史"TX FAIL=宽带噪声"全部是坏 FCLK0 分频产物（见坑 7 更正）：DAC_DMA 单音经 SMA 环回实测干净 480kHz 单音（fs/64，FFT 峰 484.7kHz、相关 0.978、杂散 −32.7dBc），判据修正（sine_lut 128 词/周期，原 fs/1024 判据错误）。三次独立复跑（11-21 23:16 / 11-22 08:48 / 11-22 09:33）全 PASS。坑 10（TX 数字调谐，skip_mode）保持遗留但优先级下调——已证明跳过调谐下 TX 数据正确。
- [x] **STEP 4 Linux/IIO（G1）——PASS（2026-11-26）**：PetaLinux 2021.2 + meta-adi 构建（5267 任务）→ JTAG 引导 Linux（关键修复：OF_SEPARATE 下必须下载 **u-boot-dtb.elf**，u-boot.elf 无 DTB 会 fdtdec_setup hang 且串口静音）→ 三 IIO 设备（ad9361-phy / cf-ad9361-lpc / dds-core）→ **RX-only 三信道 WiFi 扫描 PASS**（ch11 30dB 信噪比 20MHz OFDM 墩；TX 三重静默：DDS raw=0 + 增益 -89.75dB + TX_LO 断电）。报告：`test_ws/STEP4_G1_IIO基线报告.md`；计划：`STEP4_Linux_IIO_执行计划.md`。遗留：S7b SD 常驻、网口 PHY 未核实。
- [ ] **STEP 5 WiFi 感知（RX-only 被动）**——调研与规划已展开：`STEP5_WiFi感知_调研与规划.md`（结论：动可测/静难测/尺寸研究级；路线 P1 存在检测 → P2 被动多普勒 → P3 CSI（并 G3）→ P4 移动接收几何实验）
- [x] **STEP 6 / G3 网口前置 + GNU Radio 频偏/AM/FM——达成（2026-11-28）**：网口根因修复（PS7 ENET0 **MDIO MIO52/53**）→ Vivado/PetaLinux 全链重建 PASS；**PS PHY 物理层仍无响应**（软件链已对齐板厂，待查 PHY 复位引脚/晶振/上拉；USB3320 ULPI −110 同批待插线）。WSL GNU Radio 仿真 A1–A4 PASS。**板级三主项全 PASS**：B5 频偏（三次复现极差 **0.61Hz**，ΔLO −0.13Hz=−0.0001ppm，同源时钟吻合）、B6 AM（窄带锁相 pk/mean=1.09）、B7 FM（解调 rms 0.7013/理论 0.707，相关 **0.950**，Carson 谱验证）。关键突破链：skip-mode=2 救活设备 → **运行时扫描 RX 接口延迟（debugfs direct_reg_access 写 REG 0x006）锁定 data=7 根治随机错位** → DT 固化 `adi,rx-data-delay=<7>`；DDS 通道映射实测 **1/3=TX1**；DDS 清零必须 **devmem 直写 AXI 寄存器**（0x79024400 系，iio_attr 写路径偶发失效实锤）；writedev 长波形+长采集窗+板上找段截取为稳态时序方案。TX 收尾静默 devmem 版 ✓。**11-28 追加：千兆网口数据面 fixed-link 打通（ping 4/4 <1ms、双向 ~470Mbps、iio_info 网络上下文 5 设备枚举）+ GNU Radio 网络实时闭环三 PASS**（B5 ΔLO=3.66Hz/纯度34.4dB、B6 seg-lock corr=0.9316、B7 窄带 amp=0.4832/pk-mean=1.04；iiod 实测端口 30431、WSL2 NAT→Windows portproxy 桥、libiio 0.25↔iiod 0.24 跨版本下 gr-iio 块 segfault→ctypes 采集+GNU Radio DSP 绕开、TX/RX BB PLL 频漂→FM 窄带滑窗判据）。报告：`test_ws/STEP6_G3_网口_AMFM_频偏报告.md` §8。


## MLK 移植踩坑记录（2026-11-19）

1. 库 IP 需预编译：`LIB_DEPS` + `XILINX_LIB_DEPS` 传递依赖（共 15 个：axi_ad9361/axi_clkgen/axi_dmac/axi_hdmi_tx/axi_spdif_tx/axi_sysid/sysid_rom/util_cpack2/util_upack2/util_rfifo/util_tdd_sync/util_wfifo/util_clkdiv/util_cdc/util_axis_fifo），各自目录跑 `vivado -mode batch -source <ip>_ip.tcl` 生成 component.xml。
2. `adi_project_xilinx.tcl` 加 `_mlk7020` 器件规则（xc7z020clg484-1, not-applicable）。
3. PS7 不得用 ZC702 board preset：显式 MLK 配置（DDR3L MT41K256M16 RE-125 32bit、UART1 MIO48/49、ENET0 MIO16-27、SD0 MIO40-45、USB0 MIO28-39、QSPI MIO1-6、bank0 3.3V/bank1 1.8V、FCLK0 100/FCLK1 200）。
4. 裁剪 HDMI/SPDIF/SPI1 后：concat In12/13 必须先接 GND（ad_cpu_interrupt 会先 disconnect）；HP0 整链禁用（PCW_USE_S_AXI_HP0=0 且删除 ad_mem_hp0_interconnect），fmcomms2 只用 HP1/HP2。
5. 每次改 BD 后清空工程目录（srcs/gen/runs/cache/.xpr）再全新构建，避免陈旧 IP 产物黑盒。
6. 遗留小项（不阻塞）：XDC 中 `set_input_delay -clock rx_clk_in_p` 报 No valid object（差分时钟对象名问题）；时序已满足（slack +8.4ns），后续迭代用 create_clock+ADI 标准写法修正。
7. **【2026-11-22 重大更正】FCLK0"未使能"是误诊，`|=0x01000000` 补丁是错误**：FPGA0_CLK_CTRL(0xF8000170) **没有独立 EN 位，bit24 属 DIVISOR1 字段[26:20]**；FCLK0 门控在 APER_CLK_CTRL(0xF8000124)，ps7_init 每次都会写 0x0C200003（含 GP0 门控）。`|=0x01000000` 实际把 DIVISOR1 从 2 改成 18 → FCLK0 从 100MHz 掉到 11.11MHz → AXI/HP 慢 9× → RX dump 变宽带噪声、elf 下载错位、应用跑飞（11-21 深夜至 11-22 上午全部"神秘故障"的总根因）。正确值：`0x00200500`（DIV0=5 DIV1=2 → 100MHz），已在 ps7_init.tcl 固化。DIVISOR1 字段实证：0x00100500→200M、0x00200500→100M、0x00400500→50M。BD 缺 `PCW_EN_CLK0_PORT` 的描述仍然成立（补丁方式错了，应改 BD 的 FREQMHZ 而非置 bit24）。
8. **缺 ps7_post_config（2026-11-20 确认真根因，已修复）**：JTAG 启动流程里 ps7_init 之后必须调用 ps7_post_config()（写 SLCR 0xF8000900=0xF 使能 PS-PL 电平移位器）。FSBL 启动会自动做，纯 JTAG 流程不会。已确认旧脚本从未调用 → PS↔PL AXI 接口断，UART 正常、AXI 全挂、DAP 连带锁死。修复后验证：sysid 读到 0x00010161，AXI 全通。
9. **L3 进展（2026-11-20 11:25）**：AD9361 SPI 已工作——RF PLL/ADC 122.88MHz 锁定（cf-ad9361-lpc Successfully initialized），PRODUCT_ID 读取正常。遗留两个问题：① I2C 全地址 TXABRT（SR=0xd0，0x08-0x77 无 ACK，含 EEPROM 0x50）→ axi_iic iic_main→R7/U7 走线/方向存疑，不阻塞 AD9361；② ad9361_dig_tune_delay TX 调谐全部 32 组延迟失败 → PL→AD9361 的 TX LVDS 数据口（TX 数据线对/TX_CLK/TXNRX 极性）需核对 XDC §4.4 映射。

## STEP 4.5 — L6 RX 真实信号接收（2026-11-22 新增）
硬件条件：TX1_RX1 通路已接 2.4G 天线（6dBi）。RX1 通道真实接收空中信号。

### 判据（沿用基准 v2.0 铁律：黄金流程下载，禁手工 SLCR 补丁）
| 层 | 验证 | 判据 |
|---|---|---|
| L6a RSSI/本底 | 读 RX1 RSSI 与频谱 dump | RSSI 数值随天线存在而变化（拔天线应下降）；dump 频谱本底无宽带噪声 |
| L6b 空中信号 | 2.4G ISM 频段（WiFi/BT）扫频 dump | 在 2.4GHz 对应基带频偏处可见能量隆起（WiFi 信道间隔 5/20MHz）|
| L6c 模拟单音注入 | 若有信号源：2.4GHz+100kHz CW | FFT 出现对应频偏单音，幅度随距离/增益变化 |

### 执行要点
1. 板卡不重新上下电：沿用当前 PASS 状态，或按基准 v2.0 回归步骤重新下载（黄金流程）。
2. RX 频率设 2.4GHz ISM 段（如 2412/2437/2462MHz WiFi 1/6/11 信道），rx_lo 通过 TX/RX 共用或独立 LO 按 fmcomms2 结构确认。
3. 数据采集沿用 L5 的 DAC/ADC DMA dump + test_ws/l5_fft*.py 脚本链，dump 到 DDR 后 PC 侧 FFT。
4. GC：rx_mode 含 RF 增益控制，先用 manual gain（如 30dB）排除 AGC 干扰；对比天线 vs 50Ω 端接的本底差。
5. 预期陷阱：若无外部源，2.4G 空中信号可能弱——先以 L6a 本底/AGC 读数 PASS 即可收官，L6b 为加分项。

### 工程整理（2026-11-22 完成，commit 3c33df9）
- 根目录只保留工程（hdl/ no-OS/ scripts/ test_ws/）与 AI 交互文档（*.md）；
- AD9361 资料/板厂例程/构建日志/旧仿真工程/旧移植工作区 → `_ref/` 分类归档（不进 git）。