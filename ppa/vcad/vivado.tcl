# Vivado out-of-context synthesis + place + route for one PPA configuration.
# Environment: PPA_TOP PPA_CLK PPA_PARAMS PPA_FILES VIVADO_PART
set top    $env(PPA_TOP)
set clk_ns $env(PPA_CLK)
set part   $env(VIVADO_PART)

set_part $part
foreach f [split [string trim $env(PPA_FILES)]] {
    if {[string match *.sv $f]} { read_verilog -sv $f } else { read_verilog $f }
}

set generics {}
if {$env(PPA_PARAMS) ne ""} {
    foreach kv [split $env(PPA_PARAMS) ","] { lappend generics -generic $kv }
}

synth_design -top $top -part $part -mode out_of_context -flatten_hierarchy rebuilt {*}$generics
create_clock -name clk -period $clk_ns [get_ports clk]
# Time port-to-register and register-to-port paths too (zero external delay).
set io_in  [get_ports -quiet -filter {DIRECTION == IN && NAME != clk}]
set io_out [get_ports -quiet -filter {DIRECTION == OUT}]
if {[llength $io_in]}  { set_input_delay  -clock clk 0 $io_in }
if {[llength $io_out]} { set_output_delay -clock clk 0 $io_out }
report_utilization    -file synth_util.rpt
opt_design
place_design
phys_opt_design
route_design
report_utilization    -file util.rpt
report_timing_summary -max_paths 5 -file timing.rpt
report_power          -file power.rpt
set wns [get_property SLACK [get_timing_paths -max_paths 1 -setup]]
set fp [open summary.txt w]
puts $fp "part $part"
puts $fp "clock_ns $clk_ns"
puts $fp "wns_ns $wns"
puts $fp "version [version -short]"
close $fp
