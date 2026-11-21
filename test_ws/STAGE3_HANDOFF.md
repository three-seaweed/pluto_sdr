# Stage3 遥测 UART 电压全景 —— 交接文档

> 本文档记录 Zynq-7020 + AD9361 SDR 项目 stage3 遥测烧写流程的完整调试过程、已解决问题、当前阻塞点与下一步，供另一个 AI 直接接手继续。

## 1. 项目与目标

- **硬件**：米联客 MLK-L1-7020 载板（XC7Z020CLG484-1）+ AD-FMCOMMS3-EBZ 子卡（AD9361，FMC-LPC）。
- **工具链**：Vivado/Vitis 2021.2（装在 Windows `C:\Xilinx\`），从 WSL2 访问。
- **调试链**：FT232H JTAG 小板（VID0403/PID6014，Digilent JTAG-SMT2）；PS UART 在 COM9（CP210x，115200 8N1）。
- **目标**：烧 stage3 bit → ps7_init → 下载遥测 elf → UART 输出子卡电压全景（I2C 扫描 + AD7291 8 通道电压 + Y21 上电过渡 + AD9361 SPI 产品码）。
- **工作目录**：`/mnt/c/Users/me/seme5/SDR/zynq/test_ws/`（WSL 路径，对应 Windows `C:\Users\me\seme5\SDR\zynq\test_ws\`）。

## 2. 当前状态（一句话）

**构建全部完成，烧写流程能跑通到 `con`，但遥测 app 没有 UART 输出。** 根因已定位到「app 的 `_boot` 启动代码执行了（BSP `init_stdout` 把 UART1 CR 设成 0x114），但 `main` 没有跑起来（BRGR 仍为 0、无输出）」。下一步需确认 CPU 是卡在 `_boot` 里没调到 `main`，还是在跑 boot ROM。

## 3. 环境与工具链（已打通，照用即可）

### 3.1 Vitis GCC 在 WSL 的调用
- WSL 的 PATH 解析不了 Windows `.exe`，直接调 `arm-none-eabi-gcc` 报 `not found`。
- **已建 wrapper 目录**：`/mnt/c/Users/me/seme5/SDR/zynq/test_ws/toolbin/`，内含 26 个 `arm-none-eabi-*` bash wrapper（`exec` 调用 `.exe`）。
- 调用方式：`export PATH="/mnt/c/Users/me/seme5/SDR/zynq/test_ws/toolbin:$PATH"`，然后进 `vitis_ws3/testapp/Debug/` 跑 `make main-build`。

### 3.2 xsdb 的调用（关键）
- WSL 封装脚本 `/mnt/c/Xilinx/Vitis/2021.2/bin/xsdb` **不可用**：它找 `unwrapped/lnx64.o/rlwrap`，但实际只装了 `unwrapped/win64.o/rlwrap.exe`，报 `rlwrap: No such file or directory`（退出码 127）。
- **必须用 Windows 的 `xsdb.bat`**（真实二进制是 `rdi_xsdb.exe`，经 `setupEnv.bat → loader.bat → rdi_xsdb.exe`）：
  ```bash
  cd /mnt/c/Users/me/seme5/SDR/zynq/test_ws
  export WSLENV=""
  export HOME=""
  cmd.exe /c "C:\Xilinx\Vitis\2021.2\bin\xsdb.bat -quiet C:\Users\me\seme5\SDR\zynq\test_ws\<脚本>.tcl" > <日志>.log 2>&1
  ```
- 干净环境（`WSLENV=""`、`HOME=""`）是必需的，否则 Tcl/编译器读文件失败。

### 3.3 UART 抓取
- 脚本：`/mnt/c/Users/me/seme5/SDR/zynq/test_ws/uart_capture.ps1`（PowerShell，COM9/115200/8N1，`ReadExisting` 循环 → `Add-Content` 到 `uart_capture.log`）。
- 后台进程自 16:11 起持续运行（`powershell.exe ... uart_capture.ps1`），状态文件 `uart_capture.status` 显示 `UART_CAPTURE_STARTED COM9`。
- 每次跑 app 前建议 `: > uart_capture.log` 清空，便于区分新旧输出。

## 4. 构建状态（已解决）

### 4.1 Stage3 产物
- `stage3.xsa` + `stage3.bit`（Vivado 侧，XDC 引用已修正，BD 验证通过）：`test_ws/xsa3_x/stage3.bit`（4045663 字节）。
- 遥测 app：`test_ws/vitis_ws3/testapp/Debug/testapp.elf`（335580 字节，text 37732 / data 1176 / bss 22728）。

### 4.2 lscript.ld DDR/OCM 撞名（已修）
- 原 `build_stage3.sh` 的 `string map {ps7_ddr_0 ps7_ram_1}` 把 DDR 区（511MB，基址 0x100000）和真实 OCM `ps7_ram_1@0xFFFF0000(64KB)` 撞名，链接器取 64KB OCM，app ~70KB 的 .stack 溢出。
- **修复**：`lscript.ld` 的 DDR 区名恢复 `ps7_ddr_0`、30 个 section 改回 `>ps7_ddr_0`，删掉 `build_stage3.sh` 的 map 行。链接成功。

### 4.3 app 引脚 bug（已修）
- 原 `main.c` 用 `PIN_Y21=54`/`PIN_RESETB=55`，但 stage3 BD 只把 `gpio[0]`(→Y21)/`gpio[1]`(→A16 resetb) 经 xlslice 引到顶层，54/55 未连物理引脚 → Y21 翻转无效、子卡不上电。
- **修复**：改为 `PIN_Y21=0`、`PIN_RESETB=1`。源码在 `app_src3/main.c`，已同步到构建树 `vitis_ws3/testapp/src/main.c`。

### 4.4 app 逻辑改为「先开卡再扫描」（已改，待验证）
- 原逻辑 `Y21=0 → I2C 扫描 → Y21=1`，绿灯灭（app 卡在 Y21=1 之前的 I2C 扫描）。
- **改为**：`Y21=1` 先开卡（绿灯必亮）→ 再 I2C 扫描 → 找 AD7291 → 采样 2s → SPI。AD7291 在上电后才可能被扫到。

### 4.5 UART 波特率显式配置（已加，待验证）
- BSP `init_stdout` 把 UART1 CR 设 0x114、BRGR=0（波特率没配），CP210x 解出乱码 NUL。
- **在 app `main` 首行加**（首个 `xil_printf` 之前）：
  ```c
  Xil_Out32(STDOUT_BASEADDRESS + 0x08, 54);   // BRGR = 100MHz/(16*115200)
  Xil_Out32(STDOUT_BASEADDRESS + 0x00, 0x17);  // CR = ENABLE|TXEN|RXEN|RTS
  ```
  需 `#include "xil_io.h"`。注意：**xsdb 的 `mwr` 写 UART1 寄存器不生效**（见 §5.3），所以只能靠 app 内 CPU 写。

## 5. 核心问题与诊断历程

### 5.1 PS7 AP 不稳定（最棘手，已确认）
- **现象**：每次 `con`（运行 app）+ `rst -processor` 后，PS7 的 AP（访问端口）状态退化累积——先 DDR 写失败（`APB AP transaction error, DAP status 0xF0000021`），再 A9 目标消失、DAP 持续报 `APB AP transaction error, DAP status 0x30000021`。
- **软件恢复全部无效**：降 JTAG 时钟到 1MHz、降到 100kHz、`jtag sequence state RESET`（run-test/reset 重同步 TAP）都试过，A9 不恢复。
- **唯一恢复方式**：**断电重启载板**。
- **工作流约束**：每次跑 app 必须「断电重启 → ps7_init → dow → con」一次一用，不能连续多次 dow/con（跑过一次后 DDR 又不可访问，下次 dow 必失败）。

### 5.2 DDR 控制器复位
- 断电重启后 DDRC held in reset，`mrd 0x100000` 报 `Cannot access DDR: the controller is held in reset`。
- **必须 ps7_init 的 DDR 初始化序列释放**（ps7_init3.tcl 的 `mask_poll 0XF8006054 mask=0x00000007` 收敛即 DDRC 复位已释放），否则 `dow` 写 DDR 失败。
- ps7_init 在 FT232H 上约 15-20 分钟（mwr 阶段慢），5 个 POLL 全收敛即成功。

### 5.3 xsdb AP 写路径失效
- `mwr` 写 UART1（0xE00010xx）/ DDR 寄存器不生效（读回原值）。写 BRGR=54 读回 0；写 CR=0x17 读回 0x114。
- 但 **app 跑在 CPU 上，寄存器写有效**（BSP `init_stdout` 就把 CR 改成了 0x114）。所以 UART 波特率只能用 app 内 `Xil_Out32` 修，不能靠 xsdb mwr。

### 5.4 UART 路由与抓取（都正常）
- BD 确认 UART1 = MIO 48..49（TX=MIO48, RX=MIO49），和 stage2 一致。
- COM9 确认是 CP210x（`Win32_PnPEntity` 查得 `USB\VID_10C4&PID_EA60\... Silicon Labs CP210x ... (COM9) OK`）。
- 抓取脚本正确（COM9/115200/8N1，ReadExisting 循环写文件）。所以 UART 路径无问题，问题在 app 没往 UART 写。

### 5.5 I2C0 配置（已查清，非当前阻塞）
- stage3 BD：I2C0 是 **EMIO 模式**（`PCW_EN_EMIO_I2C0=1`、`PCW_I2C0_I2C0_IO=EMIO`），SCL/SDA 是 PL 引脚由 bitstream 路由。
- ps7_init **配置了 I2C0 外设时钟**（`PCW_I2C_PERIPHERAL_FREQMHZ=111.111115`，对应 ps7_init3.tcl 里 0xF8000Bxx 的时钟写入）——所以 I2C0 控制器有时钟，扫描不会因无时钟而阻塞。
- ps7_init3.tcl **没有写 I2C0 寄存器本身**（0xE0004xxx 零条），由 app 的 `XIicPs_CfgInitialize` 初始化。

### 5.6 当前阻塞：app 的 main 没跑起来（最新发现）
- 完整流程（断电重启后）跑通到 `con`，诊断结果：
  ```
  DDR_0x100000=0xEA000049   // elf 已加载到 DDR（0xEA 是 ARM 条件跳转前缀，是入口代码）
  UART1_CR   =0x00000114    // BSP init_stdout 设的（说明 _boot 跑过、CPU 从 DDR 执行了）
  UART1_BRGR =0x00000000    // app 内 Xil_Out32 没生效 → main 没跑到
  ```
  UART 抓取日志为空。
- **推理**：CR=0x114 是 BSP `init_stdout` 设的（说明 app 的 `_boot` 启动代码执行了、CPU 确实从 DDR 取指执行），但 BRGR=0 说明 `main` 没跑到（main 首行就是 `Xil_Out32`）。所以 **app 卡在 `_boot` 里、`init_stdout` 之后、调到 `main` 之前**；或者 CPU 实际在跑 boot ROM 而非 app。
- **elf 反汇编核查**（`arm-none-eabi-objdump`）：
  - 入口 `_vector_table@0x100000`，首条 `b _boot@0x10012c`。
  - `_boot` 是 Xilinx BSP 标准启动代码：eFUSE 检查 → 配 MMU/缓存（cr1/cr2/cr3，**并禁用 MMU**，cr1 清 bit0）→ 异常栈 → `.data`/`.bss` 初始化 → `__libc_init_array`（`.init_array` 只有 `frame_dummy`，不会挂）→ 调 `main`。
  - `main@0x1008f0`，首条 `push {fp, lr}`。
  - elf 布局正常：`.text@0x100000`、`.data@0x105360`、`.bss@0x10c008`、`.stack@0x10e0d0`（栈在 DDR 低区，DDR 可访问，非栈位置问题）。
- **未决**：需确认 CPU 是卡在 `_boot` 没调到 `main`，还是在跑 boot ROM。**读 PC 是关键**，但 xsdb 的 `reg pc` / `reg r12` 命令不被识别（报 `Unknown Tcl command 'reg'`，Tcl 把它当 shell 命令）。需查 `cmdlist`（`/mnt/c/Xilinx/Vitis/2021.2/scripts/xsdb/xsdb/cmdlist`）找正确的寄存器读取命令，或用 `mrd` 读异常栈/SP 间接判断。

## 6. 文件清单

### 6.1 源码与构建
- 遥测 app 源码：`test_ws/app_src3/main.c`（已修引脚 + Y21-first + UART 显式配置）
- 构建源（已同步）：`test_ws/vitis_ws3/testapp/src/main.c`
- 链接脚本：`test_ws/vitis_ws3/testapp/src/lscript.ld`（DDR/OCM 撞名已修）
- 构建目录：`test_ws/vitis_ws3/testapp/Debug/`（makefile、testapp.elf、testapp.elf.size、Xilinx.spec）
- BSP：`test_ws/vitis_ws3/stage3_pf/export/stage3_pf/sw/stage3_pf/standalone_domain/`（bspinclude/include/xparameters.h、xparameters_ps.h；bsplib/lib）
- stage3 BD：`test_ws/stage3_proj/stage3.srcs/sources_1/bd/sys/sys.bd`（UART1=MIO48/49、I2C0=EMIO、GPIO EMIO 64bit）
- ps7_init 脚本：`test_ws/ps7_init3.tcl`（mask_poll/mask_delay 已补丁：超时 100M→2000、加 POLL/DELAY 追踪）
- 构建脚本：`test_ws/build_stage3.sh`（已删 lscript.ld map 行）

### 6.2 诊断/烧写脚本（test_ws/ 下，均为 Tcl，用 xsdb.bat 跑）
- `run_stage3_full.tcl` —— **主烧写脚本**：rst → fpga(stage3.bit) → ps7_init → rst → dow → con → 等 18s → 读 DDR/UART 诊断 → stop。
- `run_app.tcl` —— 复用已初始化的 PS7（不重跑 ps7_init）：rst → dow → con → 等 8s → 读 BRGR/CR。**注意：跑过一次 app 后 DDR 不可访问，此脚本只在刚 ps7_init 后可用一次**。
- `test_baud.tcl` —— 用 xsdb mwr 写 BRGR=54/CR=0x17（验证 mwr 写不生效）。
- `diag_uart.tcl` —— rst→dow→con→读 DDR 入口 + UART1 CR/MR/BRGR/TXFLR/ISR。
- `probe_state.tcl` —— 纯 mrd 读 DDR/UART1/DDRC/SLCR（不 dow，快速）。
- `probe_dow_nort.tcl` —— 不复位直接 dow，看 DDRC 是否仍释放。
- `probe_jtag_clk.tcl` / `probe_recover.tcl` / `probe_recover2.tcl` / `probe_jtag_reset.tcl` —— AP 退化后的软件恢复尝试（降时钟、JTAG 复位序列，均无效）。
- `run_stage3.tcl` / `run_stage3_reset.tcl` / `run_stage3_run2.tcl` —— 早期脚本（ps7_init 复用/重置变体）。

### 6.3 日志（test_ws/ 下）
- `run_stage3_full.log` —— 最新完整流程日志（含诊断）。
- `run_app.log`、`test_baud.log`、`diag_uart.log`、`probe_*.log` —— 各诊断日志。
- `uart_capture.log` / `uart_capture.status` —— UART 抓取（目前为空）。

### 6.4 工具链
- GCC wrapper：`test_ws/toolbin/`（26 个 arm-none-eabi-* wrapper）
- xsdb：`C:\Xilinx\Vitis\2021.2\bin\xsdb.bat`（rdi_xsdb.exe 在 `.../bin/unwrapped/win64.o/`）
- BSP 源码参考：`/mnt/c/Xilinx/Vitis/2021.2/data/embeddedsw/lib/bsp/standalone_v7_3/src/common/xil_printf.c`

## 7. 关键命令速查

```bash
# 编译 app（WSL）
export PATH="/mnt/c/Users/me/seme5/SDR/zynq/test_ws/toolbin:$PATH"
cd /mnt/c/Users/me/seme5/SDR/zynq/test_ws/vitis_ws3/testapp/Debug
make main-build

# 跑 xsdb 脚本（WSL，干净环境）
cd /mnt/c/Users/me/seme5/SDR/zynq/test_ws
export WSLENV=""
export HOME=""
cmd.exe /c "C:\Xilinx\Vitis\2021.2\bin\xsdb.bat -quiet C:\Users\me\seme5\SDR\zynq\test_ws\<脚本>.tcl" > <日志>.log 2>&1

# 反汇编/查 elf（WSL）
export PATH="/mnt/c/Users/me/seme5/SDR/zynq/test_ws/toolbin:$PATH"
arm-none-eabi-objdump -d testapp.elf --start-address=0x100000 --stop-address=0x100200
arm-none-eabi-readelf -h -S -W testapp.elf
arm-none-eabi-nm testapp.elf

# 清空 UART 抓取日志
: > /mnt/c/Users/me/seme5/SDR/zynq/test_ws/uart_capture.log
```

## 8. 下一步建议（给接手 AI）

1. **确认 CPU 在跑什么**：查 `cmdlist` 找寄存器读取命令（`reg` 不可用），读 PC / SP。若 PC 在 `_boot` 范围（0x10012c-0x1008f0）说明卡在 `_boot`；若在 boot ROM 地址说明在跑 boot ROM。也可用 `mrd` 读 `.stack`（0x10e0d0）看是否有 `main` 的 `push {fp,lr}` 痕迹。
2. **若卡在 `_boot`**：重点查 MMU/缓存配置（`_boot` 禁用了 MMU，但 cr2/cr3 仍被写）、`.data`/`.bss` 初始化、`__libc_init_array`。可临时简化 app（去掉 I2C/SPI/GPIO，只留 `xil_printf("hello")` + `while(1)`）排除是 app 业务逻辑卡住。
3. **若在跑 boot ROM**：检查 BD 的启动模式配置（`ps7_init3.tcl` 里 `mwr 0XF8000008 0x0000DF0D`、`mask_write 0XF8007000 0x20000000 0x00000000`），确认是否需在 `dow` 前先 `rst -processor` 或调整启动模式为 JTAG。
4. **每跑一次 app 都要断电重启 + ps7_init**（AP 退化约束，见 §5.1）。ps7_init 约 15-20 分钟。
5. **UART 抓取进程持续运行**，跑 app 前清空 `uart_capture.log`，跑完读它。

## 9. 关键约束与坑（务必注意）

- **xsdb 用 `xsdb.bat`，不用 WSL 的 `xsdb` 脚本**（rlwrap 缺失）。
- **xsdb `mwr` 写外设/DDR 寄存器不生效**，寄存器配置只能靠 app 内 CPU 写（`Xil_Out32`）。
- **`reg` 命令不可用**，寄存器读取需另找方法。
- **PS7 AP 退化**：跑过一次 app 后 DDR 不可访问，必须断电重启 + ps7_init 才能再跑。
- **ps7_init 慢**（15-20 分钟），xsdb stdout 块缓冲，POLL 追踪要等进程退出才落盘，中途读日志会误判「卡死」（实际是慢）。
- **ps7_init3.tcl 是 CRLF 行尾**，用 Python（`newline=''`）或 sed 子串替换编辑，Edit 工具多行匹配会失败。
- **Windows 用户是 `me`**，临时目录 `C:\Users\me\AppData\Local\Temp`。
- 阶段路线背景（记忆里有）：stage1 纯 PL bit、stage2 PS7-only 测试平台（已跑通 UART）、stage3 当前遥测。版本锁定五件套：Vivado/Vitis 2021.2 + hdl_2021_r2 + no-OS 2021_R2 + ADI Linux 2021_R2 + PetaLinux 2021.2。
