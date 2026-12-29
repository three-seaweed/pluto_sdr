# run_step4_boot.tcl — STEP4 JTAG 引导 Linux（黄金流程同构，2026-11-26）
# 依据 run_l6a.tcl 定稿流程：jtag targets 1 → TCK 5MHz → rst → fpga →
# ps7_init → ps7_post_config → DDR 自检（无任何手工 SLCR 补丁）。
# 差异：不再 dow ad9361.elf，改 dow PetaLinux 的 u-boot.elf；并把
# image.ub（FIT: zImage+dtb+INITRAMFS）预载到 0x10000000（1GB DDR 内，
# bootm 从此地址引导；MLK 不是 ZynqMP，不能用 ADI README 的 0x85000000）。
# 前置：把 WSL ~/sdr/mlk_sdr/images/linux/{u-boot.elf,image.ub} 拷到
#       test_ws/boot_files/ 下。
# 运行：xsct.bat test_ws/run_step4_boot.tcl；串口 COM9 115200——u-boot 出提示符后：
#       bootm 0x10000000
set LOG [open "C:/Users/me/seme5/SDR/zynq/test_ws/step4_boot.log" w]
proc log {m} { global LOG; puts $m; flush stdout; puts $LOG $m; flush $LOG }

# 2026-11-27 对照实验定论:旧位流+旧 ps7_init+无skip 同样 tune FAIL → 三软件变量
# 全部排除,根因在 AD9361 板卡物理状态(用户侧检查项)。恢复主线组合:
# 新位流(MDIO 修复版)+ 正式 ps7_init + DT skip-mode=2(B5 已验证出可用数据)。
set BIT   "C:/Users/me/seme5/SDR/zynq/hdl/projects/fmcomms2/mlk_l1_7020/fmcomms2_mlk7020.runs/impl_1/system_top.bit"
# 2026-11-26 修正：OF_SEPARATE 构建下 u-boot.elf 不含 DTB，fdtdec_setup 失败
# → hang() 且 console 未起 → 串口全静音。必须下载 u-boot-dtb.elf（内嵌 FDT）。
set UBOOT "C:/Users/me/seme5/SDR/zynq/test_ws/boot_files/u-boot-dtb.elf"
set FIT   "C:/Users/me/seme5/SDR/zynq/test_ws/boot_files/image.ub"
# 2026-11-26 G3 网口修复:新 XSA 提取的 ps7_init(含 ENET0 MDIO MIO52/53 配置)
set PS7INIT "C:/Users/me/seme5/SDR/zynq/scripts/ps7_init_mlk.tcl"

foreach f [list $UBOOT $FIT] {
    if {![file exists $f]} { log "FATAL: missing $f（先从 WSL images/linux 拷贝）"; close $LOG; exit 1 }
}

proc l4_mrd {a} { return 0x[lindex [split [string trim [mrd -force $a]]] end] }
proc ddr_ok {} {
    foreach {a v} {0x100000 0xA5A5C3C3 0x200000 0xDEADBEEF} {
        mwr -force $a $v
        if {[l4_mrd $a] != $v} { return 0 }
    }
    return 1
}

connect
after 500
catch {jtag targets 1}
catch {jtag frequency 5000000}
log "TCK = [lindex [split [catch {jtag frequency} cur] $cur] end]"

log "---- APU stop + rst ----"
targets -set -filter {name =~ "APU*"}
stop
rst

log "---- fpga bit ----"
targets -set -filter {name =~ "xc7z*"}
if {[catch {fpga -file $BIT} e]} { log "FATAL: fpga: $e"; close $LOG; exit 1 }
log "bit loaded"

log "---- ps7_init + post_config ----"
targets -set -filter {name =~ "APU*"}
source $PS7INIT
ps7_init
log "ps7_init OK"
ps7_post_config
log "post_config OK"

log "---- DDR 自检 ----"
if {![ddr_ok]} {
    log "DDR FAIL -> 重新执行 DDR 初始化段"
    ps7_ddr_init_data_3_0
    after 500
    if {[ddr_ok]} { log "DDR OK after re-init" } else { log "FATAL: DDR still bad"; close $LOG; exit 1 }
} else {
    log "DDR OK"
}

log "---- dow u-boot.elf ----"
targets -set -filter {name =~ "*Cortex-A9 MPCore #0*"}
if {[catch {dow $UBOOT} e]} { log "FATAL: dow uboot: $e"; close $LOG; exit 1 }
log "u-boot loaded"

log "---- dow image.ub -> 0x10000000 ----"
if {[catch {dow -data $FIT 0x10000000} e]} { log "FATAL: dow fit: $e"; close $LOG; exit 1 }
set magic [l4_mrd 0x10000000]
if {$magic eq "0xD00DFEED"} {
    log "FIT magic OK (d00dfeed)"
} else {
    log "WARN: FIT magic = $magic（预期 0xD00DFEED，继续）"
}

con
log "con issued —— 串口 COM9 115200：等 U-Boot 提示符后执行  bootm 0x10000000"
log "RUN_STEP4_BOOT_DONE"
disconnect
close $LOG
exit 0
