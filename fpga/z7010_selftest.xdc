# Z7-Lite (XC7Z010-1CLG400C) self-test build: 3 pins.
#
# Board pin data from the MicroPhase Z7-Lite reference manual:
#   PL_CLK_50M = N18 (clock-capable on the 7010-CLG400)
#   PL_LED1    = P15  } active low: pin low = lit
#   PL_LED2    = U12  }
#
# The build drives the design's host SPI on-chip, so no header wiring is
# needed. LED1 = 1 Hz heartbeat, LED2 = steady on when the self-test passes.

set_property CFGBVS VCCO [current_design]
set_property CONFIG_VOLTAGE 3.3 [current_design]

set_property PACKAGE_PIN N18 [get_ports clk50]
set_property IOSTANDARD LVCMOS33 [get_ports clk50]
create_clock -period 20.000 -name clk50 [get_ports clk50]

set_property PACKAGE_PIN P15 [get_ports led_heartbeat]
set_property IOSTANDARD LVCMOS33 [get_ports led_heartbeat]
set_property DRIVE 8 [get_ports led_heartbeat]

set_property PACKAGE_PIN U12 [get_ports led_status]
set_property IOSTANDARD LVCMOS33 [get_ports led_status]
set_property DRIVE 8 [get_ports led_status]
