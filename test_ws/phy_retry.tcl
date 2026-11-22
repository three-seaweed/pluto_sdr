set LOG [open "C:/Users/me/seme5/SDR/zynq/test_ws/phy_retry.log" w]
proc log {m} { global LOG; puts $m; flush stdout; puts $LOG $m; flush $LOG }
connect
after 500
catch {jtag targets 1}
catch {jtag frequency 5000000}
targets -set -filter {name =~ "*Cortex-A9 MPCore #0*"}
proc l4_mrd {a} { return 0x[lindex [split [string trim [mrd -force $a]]] end] }
log "PHY now: [l4_mrd 0xF8006054]"
# 重跑 DDR 段并逐位等待
source "C:/Users/me/seme5/SDR/zynq/no-OS/projects/ad9361/build/app/_ide/psinit/ps7_init.tcl"
log "re-running ps7_ddr_init_data_3_0 ..."
ps7_ddr_init_data_3_0
set t0 [clock seconds]
while {1} {
    set v [l4_mrd 0xF8006054]
    if {$v == 0x7} { log "PHY = 0x7 OK after [expr [clock seconds]-$t0]s"; break }
    if {[clock seconds]-$t0 > 15} { log "PHY still $v after 15s"; break }
    after 500
}
# DDR 数据测试
foreach {a v} {0x100000 0xA5A5C3C3 0x200000 0xDEADBEEF} {
    mwr -force $a $v
    set r [l4_mrd $a]
    if {$r == $v} { log "DDR $a OK" } else { log "DDR $a FAIL rd=$r" }
}
disconnect
close $LOG
exit
