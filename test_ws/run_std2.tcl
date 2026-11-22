# run_l4_v3.tcl 鈥?exact ADI official upload.tcl (2021_R2) order + jtag freq fix
# ADI: https://github.com/analogdevicesinc/no-OS/blob/2021_R2/tools/scripts/platform/xilinx/upload.tcl
set LOG [open "C:/Users/me/seme5/SDR/zynq/test_ws/run_std2_result.log" w]
proc log {m} { global LOG; puts $m; flush stdout; puts $LOG $m; flush $LOG }

set BIT "C:/Users/me/seme5/SDR/zynq/hdl/projects/fmcomms2/mlk_l1_7020/fmcomms2_mlk7020.runs/impl_1/system_top.bit"
set ELF "C:/Users/me/seme5/SDR/zynq/no-OS/projects/ad9361/build/ad9361.elf"
set PS7INIT "C:/Users/me/seme5/SDR/zynq/no-OS/projects/ad9361/build/app/_ide/psinit/ps7_init.tcl"

connect
after 500

# -- TCK fix: select jtag cable first, then set frequency, read back --
catch {jtag targets 1}
set fl [catch {jtag frequency -list} flist]
if {!$fl && [lsearch -exact $flist 5000000] >= 0} {
    catch {jtag frequency 5000000}
}
set cur ""
catch {jtag frequency} cur
log "TCK = $cur (list: $flist)"
if {$cur ne "5000000"} {
    log "WARN: TCK not 5MHz; continuing anyway"
}

# -- ADI official sequence --
log "---- APU stop + rst ----"
set apu ""
for {set i 0} {$i < 5} {incr i} {
    set r [catch {targets -set -filter {name =~ "APU*"}} e]
    if {!$r} { set apu OK; break }
    log "APU not found (try $i): $e"
    after 3000
    catch {targets}
}
if {$apu ne "OK"} {
    # fallback: select A9 directly
    set r [catch {targets -set -filter {name =~ "*Cortex-A9*"}} e]
    if {$r} { log "FATAL: no APU/A9 target: $e"; close $LOG; exit 2 }
    log "APU missing; fell back to Cortex-A9"
}
stop
rst

log "---- fpga bit (BEFORE ps7_init, ADI official) ----"
targets -set -filter {name =~ "xc7z*"}
set t0 [clock seconds]
if {[catch {fpga -file $BIT} e]} { log "FATAL: fpga: $e"; close $LOG; exit 1 }
log "bit loaded in [expr [clock seconds]-$t0] sec"

log "---- ps7_init + post_config ----"
set r [catch {targets -set -filter {name =~ "APU*"}} e]
if {$r} { catch {targets -set -filter {name =~ "*Cortex-A9*"}} }
source $PS7INIT
set t1 [clock seconds]
ps7_init
log "ps7_init took [expr [clock seconds]-$t1] sec"
ps7_post_config
log "post_config OK"

# -- MLK 鏉垮繀闇€锛歱s7_init 涓嶅紑 FCLK0/GP0锛屽繀椤绘樉寮忚ˉ涓侊紙2026-11-21 鏁欒锛?-
proc l4_mrd {addr} { return 0x[lindex [split [string trim [mrd -force $addr]]] end] }
set av [l4_mrd 0xF8000170]
log "FCLK0 before: $av"
if {($av & 0x01000000) == 0} {
    mwr -force 0xF8000170 0x03000500
    log "FCLK0 patched: [l4_mrd 0xF8000170]"
}
set ap [l4_mrd 0xF8000124]
if {($ap & 0x00400000) == 0} {
    mwr -force 0xF8000124 [expr $ap | 0x00400000]
    log "GP0 clock patched: [l4_mrd 0xF8000124]"
}
log "CLK_STATUS: [l4_mrd 0xF800006C]"

log "---- dow elf + con ----"
set r [catch {targets -set -filter {name =~ "*Cortex-A9 MPCore #0*"}} e]
if {$r} { log "WARN A9 select: $e" }
if {[catch {dow $ELF} e]} { log "FATAL: dow: $e"; close $LOG; exit 1 }
log "elf loaded"
con
log "con issued; AD9361 init running; wait 120s"
after 120000
log "L4_BOARD_RUNNING"
disconnect
close $LOG
exit 0
