set LOG [open "C:/Users/me/seme5/SDR/zynq/test_ws/pc2.log" w]
proc log {m} { global LOG; puts $m; flush stdout; puts $LOG $m; flush $LOG }
connect
after 500
catch {jtag targets 1}
catch {jtag frequency 5000000}
targets -set -filter {name =~ "*Cortex-A9 MPCore #0*"}
catch { stop }
log "PC = [rrd pc]"
proc l4_mrd {a} { return 0x[lindex [split [string trim [mrd -force $a]]] end] }
log "vec 0x100000 = [l4_mrd 0x100000]"
log "FCLK0 = [l4_mrd 0xF8000170]  GP0 = [l4_mrd 0xF8000124]"
mwr -force 0xE0001030 0x00000058
log "wrote X"
disconnect
close $LOG
exit