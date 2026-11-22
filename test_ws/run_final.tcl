# run_final.tcl — 无补丁黄金流程（2026-11-22 定稿）
# 依据：应用全走 PS 外设（SPI/IIC/UART），不需要 GP0；FCLK0 使能会唤醒 PL 的
# 未初始化 DMA 往 DDR 乱写（dow 错位 + 应用跑飞的根因）。skip_mode=1 下 init
# 无需读 PL 寄存器，23:16 与 08:34 两次实证跑通。
set LOG [open "C:/Users/me/seme5/SDR/zynq/test_ws/run_final_result.log" w]
proc log {m} { global LOG; puts $m; flush stdout; puts $LOG $m; flush $LOG }

set BIT "C:/Users/me/seme5/SDR/zynq/hdl/projects/fmcomms2/mlk_l1_7020/fmcomms2_mlk7020.runs/impl_1/system_top.bit"
set ELF "C:/Users/me/seme5/SDR/zynq/no-OS/projects/ad9361/build/ad9361.elf"
set PS7INIT "C:/Users/me/seme5/SDR/zynq/no-OS/projects/ad9361/build/app/_ide/psinit/ps7_init.tcl"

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

log "---- dow elf + verify + con（无任何 SLCR 补丁）----"
targets -set -filter {name =~ "*Cortex-A9 MPCore #0*"}
set ok 0
for {set t 1} {$t <= 3} {incr t} {
    if {[catch {dow $ELF} e]} { log "FATAL: dow: $e"; close $LOG; exit 1 }
    if {[l4_mrd 0x100000] eq "0xEA000049"} { log "elf verify OK (try $t)"; set ok 1; break }
    log "elf skewed (try $t) -> re-dow"
}
if {!$ok} { log "FATAL: keep skewing"; close $LOG; exit 1 }
con
log "con issued; wait 150s"
after 150000
log "RUN_FINAL_DONE"
disconnect
close $LOG
exit 0
