# Z7-Lite hardware bench (JTAG/AXI-Lite on-chip test controller).
# PL_CLK_50M = N18, board reset key = P16 (active low), LED1 = P15,
# LED2 = U12 (both LEDs active low). No JP1 header pins are used: the
# test controller drives the chip's host SPI and 19 vpins internally.

set_property CFGBVS VCCO [current_design]
set_property CONFIG_VOLTAGE 3.3 [current_design]

set_property PACKAGE_PIN N18 [get_ports clk50]
set_property IOSTANDARD LVCMOS33 [get_ports clk50]
create_clock -period 20.000 -name clk50 [get_ports clk50]

set_property PACKAGE_PIN P16 [get_ports rst_btn_n]
set_property IOSTANDARD LVCMOS33 [get_ports rst_btn_n]
set_property PULLUP true [get_ports rst_btn_n]

set_property PACKAGE_PIN P15 [get_ports led_heartbeat]
set_property IOSTANDARD LVCMOS33 [get_ports led_heartbeat]
set_property DRIVE 8 [get_ports led_heartbeat]

set_property PACKAGE_PIN U12 [get_ports led_status]
set_property IOSTANDARD LVCMOS33 [get_ports led_status]
set_property DRIVE 8 [get_ports led_status]
