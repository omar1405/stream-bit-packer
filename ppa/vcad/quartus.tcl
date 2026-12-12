# Quartus Prime Pro compile (synthesis, fit, STA) on an Agilex 3 device.
# Environment: PPA_TOP PPA_CLK PPA_PARAMS PPA_FILES [QUARTUS_PART]
load_package flow
load_package project

set top    $env(PPA_TOP)
set clk_ns $env(PPA_CLK)

# Pick the largest installed Agilex 3 part, fastest grade, unless one is given.
if {[info exists env(QUARTUS_PART)] && $env(QUARTUS_PART) ne ""} {
    set part $env(QUARTUS_PART)
} else {
    set parts [lsort [get_part_list -family "Agilex 3"]]
    set best ""
    set best_key ""
    foreach p $parts {
        if {[string match *R0* $p]} { continue }
        # A3C<density><package>...<speed>: density digits follow "A3C"
        if {![regexp {^A3C[A-Z]?(\d+)} $p -> dens]} { continue }
        set key [format "%06d" $dens]
        if {[string match *6S* $p]} { append key "z" }
        if {$best eq "" || [string compare $key $best_key] > 0} {
            set best $p; set best_key $key
        }
    }
    set part $best
}

project_new ppa_$top -overwrite
set_global_assignment -name FAMILY "Agilex 3"
set_global_assignment -name DEVICE $part
set_global_assignment -name TOP_LEVEL_ENTITY $top
foreach f [split [string trim $env(PPA_FILES)]] {
    if {[string match *.sv $f]} {
        set_global_assignment -name SYSTEMVERILOG_FILE $f
    } else {
        set_global_assignment -name VERILOG_FILE $f
    }
}
if {$env(PPA_PARAMS) ne ""} {
    foreach kv [split $env(PPA_PARAMS) ","] {
        lassign [split $kv "="] k v
        set_parameter -name $k $v
    }
}
# Keep the block out of context: every port except the clock is a virtual pin.
set_instance_assignment -name VIRTUAL_PIN ON -to *
set_instance_assignment -name VIRTUAL_PIN OFF -to clk
set fp [open ppa.sdc w]
puts $fp "create_clock -name clk -period $clk_ns \[get_ports clk\]"
puts $fp "derive_clock_uncertainty"
puts $fp "set_input_delay  -clock clk 0 \[remove_from_collection \[all_inputs\] \[get_ports clk\]\]"
puts $fp "set_output_delay -clock clk 0 \[all_outputs\]"
close $fp
set_global_assignment -name SDC_FILE ppa.sdc
project_close

project_open ppa_$top
set ok 1
if {[catch {execute_module -tool syn} e]} { puts "syn failed: $e"; set ok 0 }
if {$ok && [catch {execute_module -tool fit} e]} { puts "fit failed: $e"; set ok 0 }
if {$ok && [catch {execute_module -tool sta -args "--do_report_timing"} e]} { puts "sta failed: $e"; set ok 0 }
project_close

set fp [open summary.txt w]
puts $fp "part $part"
puts $fp "clock_ns $clk_ns"
puts $fp "ok $ok"
close $fp
if {!$ok} { exit 1 }
