# l4_ila_attach.tcl v2 — attach to ALREADY-PROGRAMMED device, capture ILA
# v2: TCK 3MHz (JTAG chain has known marginal integrity), refresh retries
set prj    C:/Users/me/seme5/SDR/zynq/hdl/projects/fmcomms2/mlk_l1_7020
set ltxf   $prj/system_top_l4_ila.ltx
set outdir C:/Users/me/seme5/SDR/zynq/test_ws/l4_ila_data
file mkdir $outdir

open_hw_manager
connect_hw_server -url localhost:3121 -allow_non_jtag
set tgts [get_hw_targets]
if {[llength $tgts] == 0} { puts "L4CAP_NO_TARGET"; close_hw_manager; exit 1 }
puts "L4CAP_TARGETS: $tgts"
current_hw_target [lindex $tgts 0]
set_property PARAM.FREQUENCY 3000000 [lindex $tgts 0]
open_hw_target

set devs [get_hw_devices -filter {NAME =~ *xc7z*}]
if {[llength $devs] == 0} {
  puts "L4CAP_NO_DEVICE (all: [get_hw_devices])"
  close_hw_manager; exit 1
}
set dev [lindex $devs 0]
current_hw_device $dev
puts "L4CAP_DEVICE: $dev"

# staged refresh: first without ltx (enumerate silicon), then attach ltx
catch { set_property PROBES.FILE "" $dev }
catch { set_property FULL_PROBES.FILE "" $dev }
catch { refresh_hw_device $dev } r0
puts "L4CAP_REFRESH_NOLTX: $r0"
puts "L4CAP_ILAS_SILICON: [get_hw_ilas -quiet -of_objects $dev]"

set ok 0
for {set t 1} {$t <= 3 && !$ok} {incr t} {
  set_property PROBES.FILE $ltxf $dev
  set_property FULL_PROBES.FILE $ltxf $dev
  if {![catch { refresh_hw_device $dev } rt]} {
    set ok 1
    puts "L4CAP_REFRESH_OK try=$t"
  } else {
    puts "L4CAP_REFRESH_RETRY$t: $rt"
    after 2000
    catch { refresh_hw_device $dev } rr
  }
}
if {!$ok} { puts "L4CAP_GIVEUP_LTX"; close_hw_manager; exit 1 }

set ilas [get_hw_ilas -quiet -of_objects $dev]
if {[llength $ilas] == 0} { puts "L4CAP_NO_ILA"; close_hw_manager; exit 1 }
puts "L4CAP_ILAS: $ilas"
set ila [lindex $ilas 0]
puts "L4CAP_UUID: [catch {get_property UUID $ila} uu] $uu"
puts "L4CAP_PROBES: [get_hw_probes -quiet -of_objects $ila]"

set_property CONTROL.TRIGGER_POSITION 512 $ila
set_property CONTROL.DATA_DEPTH 1024 $ila
# 2021.2: TRIGGER_MODE is read-only; default BASIC. X compare on rx_frame = fire on anything
set frameprobe [get_hw_probes -of_objects $ila -filter {NAME =~ *rx_frame*}]
puts "L4CAP_FRAMEPROBE: $frameprobe"
catch { set_property TRIGGER_COMPARE_VALUE eq1'bX $frameprobe }

proc l4_wait_done {ila ms} {
  # official: wait_on_hw_ila (2021.2)
  if {![catch { wait_on_hw_ila $ila } err]} { return 1 }
  puts "L4CAP_WAIT_FAIL: $err"
  return 0
}

puts "L4CAP_RUN1_IMMEDIATE"
run_hw_ila -trigger_now $ila
if {![l4_wait_done $ila 60000]} {
  puts "L4CAP_RUN1_TIMEOUT_OR_DEADCLK"
  puts "L4CAP_HINT: no trigger => rx_clk(data_clk) not toggling"
} else {
  set data ""
  if {[catch { set data [upload_hw_ila_data $ila] } ue]} { puts "L4CAP_UPLOAD_FAIL: $ue" }
  if {$data ne ""} {
    write_hw_ila_data -csv_file $outdir/l4_cap1_immediate.csv $data
    write_hw_ila_data -vcd_file $outdir/l4_cap1_immediate.vcd $data
    puts "L4CAP_RUN1_EXPORTED"
  }
}

if {![catch {
  set_property TRIGGER_COMPARE_VALUE eq1'b1 $frameprobe
} err2]} {
  puts "L4CAP_RUN2_FRAME_HIGH"
  run_hw_ila $ila
  if {[l4_wait_done $ila 30000]} {
    set data ""
    if {[catch { set data [upload_hw_ila_data $ila] } ue]} { puts "L4CAP_UPLOAD2_FAIL: $ue" }
    if {$data ne ""} {
      write_hw_ila_data -csv_file $outdir/l4_cap2_frame.csv $data
      write_hw_ila_data -vcd_file $outdir/l4_cap2_frame.vcd $data
      puts "L4CAP_RUN2_EXPORTED"
    }
  } else {
    puts "L4CAP_RUN2_NO_TRIGGER: rx_frame maybe no transition"
  }
}

puts "L4CAP_DONE"
close_hw_target [lindex $tgts 0]
close_hw_manager
exit 0
