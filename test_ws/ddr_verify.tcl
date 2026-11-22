# ddr_verify.tcl — 断电后 DDR 一步确认：ps7_init + 多字连续性测试（抓 0x10 错位）
set LOG [open "C:/Users/me/seme5/SDR/zynq/test_ws/ddr_verify.log" w]
proc log {m} { global LOG; puts $m; flush stdout; puts $LOG $m; flush $LOG }
connect
after 500
catch {jtag targets 1}
catch {jtag frequency 5000000}
targets -set -filter {name =~ "APU*"}
stop
rst
source "C:/Users/me/seme5/SDR/zynq/no-OS/projects/ad9361/build/app/_ide/psinit/ps7_init.tcl"
set t0 [clock seconds]
ps7_init
log "ps7_init [expr [clock seconds]-$t0]s"
proc l4_mrd {a} { return 0x[lindex [split [string trim [mrd -force $a]]] end] }
log "PHY 0xF8006054 = [l4_mrd 0xF8006054]"
# 连续 8 字写入带序号模式，检查顺序
set base 0x100000
set vals {0x11111111 0x22222222 0x33333333 0x44444444 0x55555555 0x66666666 0x77777777 0x88888888}
set i 0
foreach v $vals {
    mwr -force [expr {$base + 4*$i}] $v
    incr i
}
set ok 1
set i 0
foreach v $vals {
    set r [l4_mrd [expr {$base + 4*$i}]]
    if {$r != $v} { log "MISMATCH @$base+[expr {4*$i}]: wr=$v rd=$r"; set ok 0 }
    incr i
}
log [expr {$ok ? "SEQUENTIAL-8 OK" : "SEQUENTIAL-8 FAIL"}]
# 再来一组独立图案
mwr -force 0x200000 0xDEADBEEF
mwr -force 0x200004 0x0BADF00D
log "0x200000=[l4_mrd 0x200000] 0x200004=[l4_mrd 0x200004] (DEADBEEF/0BADF00D)"
disconnect
close $LOG
exit
