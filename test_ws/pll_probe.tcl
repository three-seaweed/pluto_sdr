set LOG [open "C:/Users/me/seme5/SDR/zynq/test_ws/pll_probe.log" w]
proc log {m} { global LOG; puts $m; flush stdout; puts $LOG $m; flush $LOG }
connect
after 500
catch {jtag targets 1}
catch {jtag frequency 5000000}
targets -set -filter {name =~ "*Cortex-A9 MPCore #0*"}
proc l4_mrd {a} { return 0x[lindex [split [string trim [mrd -force $a]]] end] }
log "ARM_PLL_CFG 0xF8000110 = [l4_mrd 0xF8000110] (ps7_init 写 0x000FA220)"
log "ARM_PLL_CTRL 0xF8000100 = [l4_mrd 0xF8000100] (ps7_init 写 0x00028000)"
log "PLL_STATUS  0xF800010C = [l4_mrd 0xF800010C] (bit0=ARM lock)"
log "DDR_CTRL    0xF8006000 = [l4_mrd 0xF8006000]"
log "MIO_PIN0    0xF8000700 = [l4_mrd 0xF8000700] (UART MIO 配置)"
disconnect
close $LOG
exit
