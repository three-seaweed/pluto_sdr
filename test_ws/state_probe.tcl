# state_probe.tcl — inspect PS state after this morning's silent run
set LOG [open "C:/Users/me/seme5/SDR/zynq/test_ws/state_probe.log" w]
proc log {m} { global LOG; puts $m; flush stdout; puts $LOG $m; flush $LOG }
connect
after 500
catch {jtag targets 1}
catch {jtag frequency 5000000}
targets -set -filter {name =~ "*Cortex-A9 MPCore #0*"}
after 500
catch { stop } st
log "stop: $st"
log "PC: [rrd pc]"
catch { log "CPSR: [rrd cpsr]" }
proc l4_mrd {a} { return 0x[lindex [split [string trim [mrd -force $a]]] end] }
log "CLK_STATUS  0xF800006C = [l4_mrd 0xF800006C]"
log "FCLK0       0xF8000170 = [l4_mrd 0xF8000170]"
log "APER        0xF8000124 = [l4_mrd 0xF8000124]"
log "UART1 CR    0xE0001000 = [l4_mrd 0xE0001000]"
log "UART1 SR    0xE0001002... 0xE000002C style; use 0xE0001000+0x2C"
log "UART1 SR    0xE000102C = [l4_mrd 0xE000102C]"
log "DDR test:"
mwr -force 0x100000 0xA5A5C3C3
log "DDR readback [l4_mrd 0x100000]"
disconnect
close $LOG
exit
