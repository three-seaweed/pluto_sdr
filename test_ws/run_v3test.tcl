# run_v3test.tcl — decisive: nodbg bit + yesterday's v3 elf (ad9361_l5.elf.bak)
set LOG [open "C:/Users/me/seme5/SDR/zynq/test_ws/run_v3test_result.log" w]
proc log {m} { global LOG; puts $m; flush stdout; puts $LOG $m; flush $LOG }

set BIT "C:/Users/me/seme5/SDR/zynq/hdl/projects/fmcomms2/mlk_l1_7020/system_top_l4_nodbg.bit"
set ELF "C:/Users/me/seme5/SDR/zynq/test_ws/ad9361_l5.elf.bak"
set PS7INIT "C:/Users/me/seme5/SDR/zynq/no-OS/projects/ad9361/build/app/_ide/psinit/ps7_init.tcl"

connect
after 500
catch {jtag targets 1}
catch {jtag frequency 5000000}
set cur ""
catch {jtag frequency} cur
log "TCK = $cur"

log "---- APU stop + rst ----"
targets -set -filter {name =~ "APU*"}
stop
rst

log "---- fpga nodbg bit ----"
targets -set -filter {name =~ "xc7z*"}
if {[catch {fpga -file $BIT} e]} { log "FATAL: fpga: $e"; close $LOG; exit 1 }
log "bit loaded"

log "---- ps7_init + post_config ----"
targets -set -filter {name =~ "APU*"}
source $PS7INIT
ps7_init
ps7_post_config
log "ps7 OK"

log "---- dow v3 elf + con ----"
targets -set -filter {name =~ "*Cortex-A9 MPCore #0*"}
if {[catch {dow $ELF} e]} { log "FATAL: dow: $e"; close $LOG; exit 1 }
con
log "con issued; wait 150s"
after 150000
log "DONE"
disconnect
close $LOG
exit 0
