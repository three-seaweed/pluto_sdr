# ddr_dowcheck.tcl — dow elf 后对比向量表，验证块传输路径无错位
set LOG [open "C:/Users/me/seme5/SDR/zynq/test_ws/ddr_dowcheck.log" w]
proc log {m} { global LOG; puts $m; flush stdout; puts $LOG $m; flush $LOG }
connect
after 500
catch {jtag targets 1}
catch {jtag frequency 5000000}
targets -set -filter {name =~ "*Cortex-A9 MPCore #0*"}
set ELF "C:/Users/me/seme5/SDR/zynq/no-OS/projects/ad9361/build/ad9361.elf"
log "dow elf ..."
dow $ELF
log "dow done"
proc l4_mrd {a} { return 0x[lindex [split [string trim [mrd -force $a]]] end] }
set expect {0xEA000049 0xEA000025 0xEA00002B 0xEA00003B 0xEA000032 0xE320F000 0xEA000000 0xEA00000F}
set ok 1
for {set i 0} {$i < 8} {incr i} {
    set a [expr {0x100000 + 4*$i}]
    set r [l4_mrd $a]
    set e [lindex $expect $i]
    if {$r != $e} { log "MISMATCH @$a: want=$e got=$r"; set ok 0 }
}
log [expr {$ok ? "VECTOR-TABLE MATCH - dow+DDR 数据通路无误" : "VECTOR-TABLE MISMATCH"}]
# 顺便测运行
con
log "con issued"
after 60000
catch { stop }
log "PC after 60s run: [rrd pc]"
disconnect
close $LOG
exit
