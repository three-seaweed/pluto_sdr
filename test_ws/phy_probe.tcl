set LOG [open "C:/Users/me/seme5/SDR/zynq/test_ws/phy_probe.log" w]
proc log {m} { global LOG; puts $m; flush stdout; puts $LOG $m; flush $LOG }
connect
after 500
catch {jtag targets 1}
catch {jtag frequency 5000000}
targets -set -filter {name =~ "*Cortex-A9 MPCore #0*"}
proc l4_mrd {a} { return 0x[lindex [split [string trim [mrd -force $a]]] end] }
log "DDR PHY init 0xF8006054 = [l4_mrd 0xF8006054] (要 0x7: two DDR byte-lane PLL+DLL ready)"
log "DDR PLL lock  0xF8000B74 = [l4_mrd 0xF8000B74] (bit13 要 1)"
log "DDRC CTRL     0xF8006000 = [l4_mrd 0xF8006000]"
log "GT count low  0xF8F00200 = [l4_mrd 0xF8F00200]"
after 1000
log "GT count low (1s later) = [l4_mrd 0xF8F00200] (不变=全局定时器死)"
disconnect
close $LOG
exit
