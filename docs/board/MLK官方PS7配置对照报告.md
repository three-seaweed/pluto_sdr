# 米联客官方工程 PS7 配置对照报告（3-1-01_ex_fpga_base_L1_7020）

日期：2026-11-20
来源：`C:\Users\me\seme5\SDR\V22\03_soc_demo\3-1_ex_soc_fpga\3-1-01_ex_fpga_base_L1_7020.rar`
解包位置：`C:\Users\me\seme5\SDR\zynq\ref_soc\3-1-01\`（UnRAR 成功，All OK；本机无 7z，使用 `C:\Program Files\WinRAR\UnRAR.exe`）

## 1. 使用的官方工程文件

- 工程一（PS+最小 SoC，最完整）：
  - BD：`ref_soc\3-1-01\CH04_boot\soc_prj\soc_prj.srcs\sources_1\bd\system\system.bd`
  - ps7_init：`ref_soc\3-1-01\APPX_2_run_led_boot\soc_prj\fpga_prj.gen\sources_1\bd\system\ip\system_processing_system7_0_1\ps7_init.c/.tcl`
  - XSA：`ref_soc\3-1-01\CH04_boot\soc_sdk\soc_base\hw\system_wrapper.xsa`（内含相同 ps7_init）
- CH31_block_design 的 system.bd 只有 8KB、无 PS7 参数（是占位/未生成产物），不作参考。
- 33 个章节工程共用同一套 PS7 配置（package clg485，即 clg484 7020 器件）。

## 2. 关键 SLCR 寄存器写入对照（ps7_init，官方 vs 我们）

ps7_init.c/.tcl 中所有 32 条目标里（含 DDR/pin MIO 各重复 section），以下寄存器的 mask/value 唯一且一致：

| 寄存器 | 名称 | 官方 mask | 官方 value | 我们当前 mask | 我们当前 value | 差异 |
|---|---|---|---|---|---|---|
| 0xF8000170 | FPGA0_CLK_CTRL | 0x03F03F30 | **0x00400500** | 0x03F03F30 | 0x00200500 | **仅 DIVISOR1 不同（4 vs 2）** |
| 0xF8000174/178/17C | FPGA1/2/3_CLK_CTRL | 未写入 | 未写入 | — | — | 官方根本不配 FPGA1~3 |
| 0xF8000124 | APER_CLK_CTRL | 0xFFF00003 | 0x0C200003 | 0xFFF00003 | 0x0C200003 | **完全相同** |
| 0xF8000110 | DDR_PLL_CTRL | 0x003FFFF0 | 0x000FA220 | — | — | 该寄存器是 DDR PLL，与 GP0 无关 |

### 0xF8000170 逐域拆解（官方，来自 ps7_init.c 注释）

```
SRCSEL  [5:4]   = 0x0   (mask 0x00000030, val 0x00000000)  ; IO PLL
DIVISOR0[13:8]  = 0x5   (mask 0x00003F00, val 0x00000500)
DIVISOR1[25:20] = 0x4   (mask 0x03F00000, val 0x00400000)  ; 官方
EMIT_MASKWRITE(0XF8000170, 0x03F03F30U, 0x00400500U)
```

- 注意：bit24 落在 DIVISOR1[25:20] 字段内部（= DIVISOR1 的 bit4，权重16）。官方 Vivado 生成器**从来**不单独写 bit24 —— mask 0x03F03F30 与我们完全一致，这是 Vivado 标准行为，不是差异点。
- 官方 DIVISOR1=4（对应 PCW_FPGA0_PERIPHERAL_FREQMHZ=50：IO PLL 1000MHz /5 /4 = 50MHz）；我们 DIVISOR1=2（= /5 /2 = 100MHz，即我们设了 FPGA0=100MHz）。两者 DIVISOR1 都非零。
- BD 层面官方也设了 `PCW_CLK0_FREQ = 10_000_000`（默认残留值，EN_CLK0=0 时无效）。

### 0xF8000124 (APER_CLK_CTRL) 拆解（官方 = 我们）

```
DDR_3XCLKACT      [0]   = 1
(对应低位域)      [1]   = 1
[25:20] = 0x2, [31:26] = 0x3   ; AMBA 互连时钟（含 GP0/GP1 APER 时钟门控）全开
EMIT_MASKWRITE(0XF8000124, 0xFFF00003U, 0x0C200003U)
```

GP0/GP1 的 APER 时钟门控在官方工程里同样是打开的（与我们的值一致）。

## 3. 官方 PS7（BD）配置要点（CH04_boot system.bd）

| 参数 | 官方值 |
|---|---|
| PCW_EN_CLK0_PORT / 1 / 2 / 3 | **0 / 0 / 0 / 0（全部关闭！）** |
| PCW_EN_RST0_PORT / 1 / 2 / 3 | 0 / 0 / 0 / 0 |
| PCW_FPGA0/1_PERIPHERAL_FREQMHZ | 50 / 100（默认残留，未启用） |
| PCW_USE_M_AXI_GP0 / GP1 | **0 / 0（不用 GP 口）** |
| PCW_USE_S_AXI_GP0 / GP1 | 0 / 0 |
| UART | UART1 = MIO48..49, 115200；UART0 关 |
| SPI0/SPI1、EMIO SPI | 全关（SPI_PERIPHERAL_VALID=0，全走 PL 或软件模拟） |
| GPIO | MIO GPIO；EMIO GPIO 关闭 |
| ENET0 / USB0 / QSPI | 开 |
| DDR | MT41K256M16 RE-125，32bit，DDR3L(Low Voltage)，533.333MHz |
| PACKAGE | clg485（应为 clg484 笔误，xc7z020clg484-1） |

**重要结论 A**：官方这个基础教程工程**根本没有启用任何 FCLK 端口、也没用 M_AXI_GP**。ps7_init 里 0xF8000170 的 DIVISOR1=4 只是 IP 生成器按 FPGA0_PERIPHERAL_FREQMHZ=50 的默认参数写出的分频值，PL 侧时钟在官方教程里由普通 PL 引脚时钟或别的途径提供。因此"官方 PS7 怎么配 FCLK0"这个问题没有直接答案——官方没配。

**重要结论 B（最关键）**：`PCW_EN_CLK0_PORT` 缺失/为 0 的真实后果是 **BD 里 PS7 根本没有 FCLK_CLK0 端口可连**（而非仅是 SLCR bit24）。若我们的 BD 里 FCLK_CLK0 未启用/未连，AXI 侧 ACLK 无源，表现正是 AXI 全挂死。ps7_init 的 0xF8000170 mask/value 本身并不是问题根源——官方与我们的 mask 相同，且 DIVISOR1 都非零。

## 4. AXI4 专题 PDF（3-2-03，202页）时钟惯例

PDF 正文几乎全是截图，可提取文本有限，但第 189 页（页码192）的顶层 HDL 明确了惯例：

- `pl_clk0`（= PS FCLK_CLK0 经 wrapper 出来的时钟）直接作为所有 AXI IP 的 `s_axis_aclk / M_AXI_ACLK`；
- 复位用 `proc_sys_reset` 的 `peripheral_aresetn`，并与 EMIO GPIO（`gpio_rtl_tri_o`）相与后作为最终复位释放条件；
- 即：**FCLK_CLK0 → proc_sys_reset → AXI IP ACLK/ARESETN**，这是米联客所有 ZYNQ 工程的固定套路。

## 5. 结论：让 FCLK0 输出并让 AXI GP0 工作需要什么

对 `hdl/projects/common/mlk_l1_7020/mlk_system_bd.tcl` 的修改（官方对照后确定）：

1. **必须加**：
   ```tcl
   set_property -dict [list \
     CONFIG.PCW_EN_CLK0_PORT {1} \
     CONFIG.PCW_EN_RST0_PORT {1} \
     CONFIG.PCW_FPGA0_PERIPHERAL_FREQMHZ {100} \
     CONFIG.PCW_USE_M_AXI_GP0 {1} \
   ] $ps7
   ```
   `PCW_CLK0_FREQ` 让 Vivado 自动算（会写 100000000）。
2. **连接**：`FCLK_CLK0` → `proc_sys_reset(0)` 的 slowest_sync_clk 与 `M_AXI_GP0_ACLK`，`ext_reset_in` 接 FCLK_RESET0_N；GP0 的 ACLK 也接 FCLK0。
3. **重新生成 ps7_init**：改完 BD 后务必删除/重生成 output products（.gen 目录），否则旧 ps7_init（没有 FCLK0 的版本）仍会被打进 FSBL——这可能正是当前"bit24 为 0"的直接原因（用了陈旧的 ps7_init）。
4. 预期新 ps7_init 中 `0xF8000170` 的 value 会随 FPGA0=100MHz 变为 DIVISOR1=2 附近（IO PLL 1000/5/2=100），mask 仍为 0x03F03F30；APER_CLK_CTRL (0x0C200003) 已与官方一致、GP0 时钟门控已开，无需改。
5. 0xF8000110 是 DDR PLL 控制寄存器，与 GP0 无关，官方 mask 0x003FFFF0 / value 0x000FA220。

一句话：**SLCR 层面官方和我们没有实质差异；缺的是 BD 里 PCW_EN_CLK0_PORT/PCW_EN_RST0_PORT（导致 FCLK_CLK0 端口不存在、无法给 AXI ACLK 供时钟），以及可能未重新生成 ps7_init。**
