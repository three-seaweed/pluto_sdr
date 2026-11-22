set LOG [open "C:/Users/me/seme5/SDR/zynq/test_ws/ddr_probe.log" w]
proc log {m} { global LOG; puts $m; flush stdout; puts $LOG $m; flush $LOG }
connect
after 500
catch {jtag targets 1}
catch {jtag frequency 5000000}
targets -set -filter {name =~ "*Cortex-A9 MPCore #0*"}
catch { stop }
proc l4_mrd {a} { return 0x[lindex [split [string trim [mrd -force $a]]] end] }
# DDR init 关键寄存器检查
log "DDR_URGENT 0xF8006018 = [l4_mrd 0xF8006018]"
log "DDRC_CTRL  0xF8006000 = [l4_mrd 0xF8006000] (bit0=enable, ps7_init 后应为 0x81/0x80E1)"
log "DDR_MODE   0xF8006060 = [l4_mrd 0xF8006060]"
# 多点读写测试
foreach {a v} {0x100000 0xA5A5C3C3 0x100004 0x12345678 0x200000 0xDEADBEEF 0x400000 0x0BADF00D} {
    mwr -force $a $v
    set r [l4_mrd $a]
    if {$r == $v} { log "DDR $a wr=$v rd=$r OK" } else { log "DDR $a wr=$v rd=$r FAIL" }
}
log "PC: [rrd pc]"
disconnect
close $LOG
exit
