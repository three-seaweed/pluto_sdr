set LOG [open "C:/Users/me/seme5/SDR/zynq/test_ws/pc_probe.log" w]
proc log {m} { global LOG; puts $m; flush stdout; puts $LOG $m; flush $LOG }
connect
after 500
catch {jtag targets 1}
catch {jtag frequency 5000000}
targets -set -filter {name =~ "*Cortex-A9 MPCore #0*"}
catch { stop }
log "PC = [rrd pc]"
catch { log "LR = [rrd lr]" }
proc l4_mrd {a} { return 0x[lindex [split [string trim [mrd -force $a]]] end] }
log "0x100000 = [l4_mrd 0x100000] (want EA000049)"
log "0x100010 = [l4_mrd 0x100010] (want EA000032)"
log "FCLK0 = [l4_mrd 0xF8000170]"
# UART FIFO 再测一发
mwr -force 0xE0001030 0x00000059
log "wrote 'Y'"
disconnect
close $LOG
exit
