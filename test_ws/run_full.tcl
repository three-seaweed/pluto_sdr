# run_full.tcl — robust golden flow: ADI order + TCK + FCLK0/GP0 + DDR 自检自愈
set LOG [open "C:/Users/me/seme5/SDR/zynq/test_ws/run_full_result.log" w]
proc log {m} { global LOG; puts $m; flush stdout; puts $LOG $m; flush $LOG }

set BIT "C:/Users/me/seme5/SDR/zynq/hdl/projects/fmcomms2/mlk_l1_7020/fmcomms2_mlk7020.runs/impl_1/system_top.bit"
set ELF "C:/Users/me/seme5/SDR/zynq/no-OS/projects/ad9361/build/ad9361.elf"
set PS7INIT "C:/Users/me/seme5/SDR/zynq/no-OS/projects/ad9361/build/app/_ide/psinit/ps7_init.tcl"

proc l4_mrd {a} { return 0x[lindex [split [string trim [mrd -force $a]]] end] }
proc ddr_ok {} {
    foreach {a v} {0x100000 0xA5A5C3C3 0x100004 0x12345678 0x200000 0xDEADBEEF} {
        mwr -force $a $v
        if {[l4_mrd $a] != $v} { return 0 }
    }
    return 1
}

connect
after 500
catch {jtag targets 1}
catch {jtag frequency 5000000}
log "TCK = [catch {jtag frequency} cur] $cur"

log "---- APU stop + rst ----"
targets -set -filter {name =~ "APU*"}
stop
rst

log "---- fpga bit ----"
targets -set -filter {name =~ "xc7z*"}
if {[catch {fpga -file $BIT} e]} { log "FATAL: fpga: $e"; close $LOG; exit 1 }
log "bit loaded"

log "---- ps7_init + post_config ----"
targets -set -filter {name =~ "APU*"}
source $PS7INIT
set t1 [clock seconds]
ps7_init
log "ps7_init took [expr [clock seconds]-$t1] sec"
ps7_post_config
log "post_config OK"

log "---- DDR 自检 ----"
if {[l4_mrd 0xF8006054] != 0x7} { log "PHY = [l4_mrd 0xF8006054] (want 7)" }
if {![ddr_ok]} {
    log "DDR FAIL -> retrain DDR section with inter-write delays (up to 3 tries)"
    for {set try 1} {$try <= 3} {incr try} {
        mwr -force 0xF8006000 0x00000080
        after 10
        # hook mask_write：每 16 次写插入 1ms 延时
        if {[llength [info commands orig_mask_write]] == 0} { rename mask_write orig_mask_write }
        set ::mw_count 0
        proc mask_write {a m v} {
            orig_mask_write $a $m $v
            incr ::mw_count
            if {$::mw_count % 16 == 0} { after 1 }
        }
        set n 0
        ps7_ddr_init_data_3_0
        set n $::mw_count
        rename mask_write {}
        rename orig_mask_write mask_write
        log "retrain try $try: $n delayed writes done"
        set t0 [clock seconds]
        while {[clock seconds] - $t0 < 10} {
            if {[l4_mrd 0xF8006054] == 0x7} break
            after 200
        }
        log "PHY after try $try: [l4_mrd 0xF8006054]"
        if {[ddr_ok]} { log "DDR OK after retrain try $try"; break }
        log "DDR still bad after try $try"
    }
} else {
    log "DDR OK (first try)"
}

log "---- dow elf (BEFORE patches; FCLK0/GP0 使能后下载会错位) ----"
targets -set -filter {name =~ "*Cortex-A9 MPCore #0*"}
set ok 0
for {set t 1} {$t <= 3} {incr t} {
    if {[catch {dow $ELF} e]} { log "FATAL: dow: $e"; close $LOG; exit 1 }
    set r0 [l4_mrd 0x100000]
    if {$r0 eq "0xEA000049"} {
        log "elf verify OK (try $t)"
        set ok 1
        break
    }
    log "elf SKEWED at 0x100000=$r0 (try $t) -> re-dow"
}
if {!$ok} { log "FATAL: elf download keeps skewing"; close $LOG; exit 1 }

log "---- FCLK0 / GP0 补丁 (下载后、con 前) ----"
targets -set -filter {name =~ "APU*"}
set av [l4_mrd 0xF8000170]
if {($av & 0x01000000) == 0} {
    mwr -force 0xF8000170 0x03000500
    log "FCLK0 patched"
}
set ap [l4_mrd 0xF8000124]
if {($ap & 0x00400000) == 0} {
    mwr -force 0xF8000124 [expr {$ap | 0x00400000}]
    log "GP0 patched"
}
targets -set -filter {name =~ "*Cortex-A9 MPCore #0*"}
con
log "con issued; wait 150s"
after 150000
log "RUN_FULL_DONE"
disconnect
close $LOG
exit 0
