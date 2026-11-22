# bisect_dow.tcl — 定位哪一步让 dow 产生 0x10 错位
# 用法: xsct bisect_dow.tcl <mode>   mode = bare|fpga|post|fclk|all
set LOG [open "C:/Users/me/seme5/SDR/zynq/test_ws/bisect_dow.log" a]
proc log {m} { global LOG; puts $m; flush stdout; puts $LOG $m; flush $LOG }
set mode [lindex $argv 0]
set steps [split $mode "+"]
set BIT "C:/Users/me/seme5/SDR/zynq/hdl/projects/fmcomms2/mlk_l1_7020/fmcomms2_mlk7020.runs/impl_1/system_top.bit"
set ELF "C:/Users/me/seme5/SDR/zynq/no-OS/projects/ad9361/build/ad9361.elf"
set PS7INIT "C:/Users/me/seme5/SDR/zynq/no-OS/projects/ad9361/build/app/_ide/psinit/ps7_init.tcl"
log "========== MODE=$mode =========="
connect
after 500
catch {jtag targets 1}
catch {jtag frequency 5000000}
targets -set -filter {name =~ "APU*"}
stop
rst
if {[lsearch -exact $steps "fpga"] >= 0} {
    targets -set -filter {name =~ "xc7z*"}
    catch { fpga -file $BIT }
    targets -set -filter {name =~ "APU*"}
    log "fpga done"
}
if {[lsearch -exact $steps "post"] >= 0} {
    source $PS7INIT
    ps7_init
    ps7_post_config
    log "ps7+post done"
}
proc l4_mrd {a} { return 0x[lindex [split [string trim [mrd -force $a]]] end] }
if {[lsearch -exact $steps "fclk"] >= 0} {
    mwr -force 0xF8000170 0x03000500
    log "FCLK0 patch done"
}
if {[lsearch -exact $steps "gp0"] >= 0} {
    set ap [l4_mrd 0xF8000124]
    mwr -force 0xF8000124 [expr {$ap | 0x00400000}]
    log "GP0 patch done"
}
targets -set -filter {name =~ "*Cortex-A9 MPCore #0*"}
dow $ELF
set r0 [l4_mrd 0x100000]
set r4 [l4_mrd 0x100004]
log "after dow: 0x100000=$r0 0x100004=$r4"
if {$r0 eq "0xEA000049"} { log "RESULT $mode: CORRECT" } else { log "RESULT $mode: SKEWED/BAD" }
disconnect
close $LOG
exit
