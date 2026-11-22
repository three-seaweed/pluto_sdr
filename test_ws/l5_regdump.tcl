# l5_regdump.tcl — post-run register evidence dump (no download, read-only)
set LOG [open "C:/Users/me/seme5/SDR/zynq/test_ws/l5_regdump.log" w]
proc log {m} { global LOG; puts $m; puts $LOG $m; flush $LOG }
proc rd {a} { return [lindex [split [string trim [mrd -force $a]]] end] }
proc show {name a} { log "$name @ $a = [rd $a]" }

connect
after 500
catch {jtag targets 1}
catch {jtag frequency 5000000}
targets -set -filter {name =~ "APU*"}
stop

log "---- SLCR ----"
show FCLK0_CTRL      0xF8000170
show FCLK1_CTRL      0xF8000180
show IO_PLL          0xF8000100
show APER_CLK_CTRL   0xF8000124

log "---- axi_ad9361 RX core (0x79020000) ----"
show RX_ID           0x79020000
show RX_STATUS       0x79020044
show RX_CLK_FREQ     0x7902004C
show RX_CLK_RATIO    0x79020050

log "---- axi_ad9361 TX core (0x79024000) ----"
show TX_ID           0x79024000
# TX dac common block: base 0x79024000+0x2000, regs 0x10/0x15/0x17/0x22 (7'hxx<<2)
show TX_DAC_RESETN   0x79026040
show TX_DAC_CLKCNT   0x79026054
show TX_DAC_STATUS   0x7902605C
show TX_DAC_UNF      0x79026088
show TX_DAC_SYNC     0x79026044
show TX_DAC_CONF     0x79026048

log "---- TX DMAC (0x7C420000) ----"
show TX_DMAC_CTRL    0x7C420400
show TX_DMAC_FLAGS   0x7C42040C
show TX_DMAC_XLEN    0x7C420418
show TX_DMAC_DONE    0x7C420428
show TX_DMAC_IRQP    0x7C420084

log "---- RX DMAC (0x7C400000) ----"
show RX_DMAC_CTRL    0x7C400400
show RX_DMAC_DONE    0x7C400428
show RX_DMAC_IRQP    0x7C400084

disconnect
close $LOG
exit 0
