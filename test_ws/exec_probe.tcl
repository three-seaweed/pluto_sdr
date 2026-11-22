# exec_probe.tcl — CPU 到底有没有跑？UART 硬件通不通？
set LOG [open "C:/Users/me/seme5/SDR/zynq/test_ws/exec_probe.log" w]
proc log {m} { global LOG; puts $m; flush stdout; puts $LOG $m; flush $LOG }
connect
after 500
catch {jtag targets 1}
catch {jtag frequency 5000000}
targets -set -filter {name =~ "*Cortex-A9 MPCore #0*"}
catch { stop }
log "PC  = [rrd pc]"
catch { log "CPSR mode: [rrd cpsr]" }
catch { log "SP  = [rrd sp]" }
catch { log "LR  = [rrd lr]" }
# DDR 里 elf 入口处是否还是 elf 代码
proc l4_mrd {a} { return 0x[lindex [split [string trim [mrd -force $a]]] end] }
log "entry 0x100000 = [l4_mrd 0x100000] (elf 首指令)"
log "0x100004 = [l4_mrd 0x100004]"
# UART1 TX 硬件测试：直接写 FIFO 一个字符 'Z'
log "UART SR = [l4_mrd 0xE000102C]"
mwr -force 0xE0001030 0x0000005A
after 100
log "wrote 'Z' to TX FIFO; check COM9"
disconnect
close $LOG
exit
