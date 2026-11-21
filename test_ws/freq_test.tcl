# freq_test.tcl — verify jtag frequency can be set correctly + time DAP access
set LOG [open "C:/Users/me/seme5/SDR/zynq/test_ws/freq_test.log" w]
proc log {m} { global LOG; puts $m; flush stdout; puts $LOG $m; flush $LOG }
connect
after 500
log "--- jtag targets ---"
log [jtag targets]
log "--- select jtag target 1 (cable) ---"
log [catch {jtag targets 1} e1] 
log $e1
log "--- frequency -list ---"
log [catch {jtag frequency -list} fl]
log $fl
log "--- set 5000000 ---"
log [catch {jtag frequency 5000000} fs]
log $fs
log "--- readback ---"
log [catch {jtag frequency} fb]
log $fb
log "--- time 20 x mrd 0xF8000170 ---"
set t0 [clock milliseconds]
for {set i 0} {$i < 20} {incr i} { catch {mrd -force 0xF8000170} }
log "20 mrd took [expr [clock milliseconds]-$t0] ms"
disconnect
close $LOG
exit
