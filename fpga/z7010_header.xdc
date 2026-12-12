# Z7-Lite (XC7Z010-1CLG400C) full header bench.
#
# Pin data: MicroPhase Z7-Lite reference manual (JP1 header, positions 1-26).
#   PL_CLK_50M = N18 (clock-capable), PL_KEY1 = P16 (active low),
#   PL_LED1 = P15 (active low).
# JP1 position 11/12 are 5 V and GND, so GPIO1_5P/5N sit at positions 13/14.
#
#   TT signal     ball  JP1 pin   role
#   ui_in[0]      N17   1         host CS
#   ui_in[1]      P18   2         host SCLK
#   ui_in[2]      R16   3         host MOSI
#   ui_in[3]      R17   4
#   ui_in[4]      T16   5
#   ui_in[5]      U17   6
#   ui_in[6]      W18   7         UART RX in the demo programs
#   ui_in[7]      W19   8
#   uo_out[0]     Y18   9         host MISO
#   uo_out[1]     Y19   10
#   uo_out[2]     Y16   13
#   uo_out[3]     Y17   14
#   uo_out[4]     V17   15
#   uo_out[5]     V18   16
#   uo_out[6]     W14   17
#   uo_out[7]     Y14   18
#   uio[0]        V16   19
#   uio[1]        W16   20
#   uio[2]        T17   21
#   uio[3]        R18   22        UART TX in the demo programs
#   uio[4]        V12   23
#   uio[5]        W13   24
#   uio[6]        T14   25
#   uio[7]        T15   26
#
# GPIO1_17P/T12 and GPIO1_17N/U12 are the board's PL_KEY2 and PL_LED2, and
# P15 is PL_LED1, so this map stops at pair 11 and leaves those alone.

set_property CFGBVS VCCO [current_design]
set_property CONFIG_VOLTAGE 3.3 [current_design]

# ---------------------------------------------------------------- clock
set_property PACKAGE_PIN N18 [get_ports clk50]
set_property IOSTANDARD LVCMOS33 [get_ports clk50]
create_clock -period 20.000 -name clk50 [get_ports clk50]

# ---------------------------------------------------------------- reset
set_property PACKAGE_PIN P16 [get_ports rst_btn_n]
set_property IOSTANDARD LVCMOS33 [get_ports rst_btn_n]
set_property PULLUP true [get_ports rst_btn_n]

# ---------------------------------------------------------------- led
set_property PACKAGE_PIN P15 [get_ports led_heartbeat]
set_property IOSTANDARD LVCMOS33 [get_ports led_heartbeat]
set_property DRIVE 8 [get_ports led_heartbeat]

# -------------------------------------------------------------- ui_in
set_property PACKAGE_PIN N17 [get_ports {ui_in[0]}]
set_property PACKAGE_PIN P18 [get_ports {ui_in[1]}]
set_property PACKAGE_PIN R16 [get_ports {ui_in[2]}]
set_property PACKAGE_PIN R17 [get_ports {ui_in[3]}]
set_property PACKAGE_PIN T16 [get_ports {ui_in[4]}]
set_property PACKAGE_PIN U17 [get_ports {ui_in[5]}]
set_property PACKAGE_PIN W18 [get_ports {ui_in[6]}]
set_property PACKAGE_PIN W19 [get_ports {ui_in[7]}]

# -------------------------------------------------------------- uo_out
set_property PACKAGE_PIN Y18 [get_ports {uo_out[0]}]
set_property PACKAGE_PIN Y19 [get_ports {uo_out[1]}]
set_property PACKAGE_PIN Y16 [get_ports {uo_out[2]}]
set_property PACKAGE_PIN Y17 [get_ports {uo_out[3]}]
set_property PACKAGE_PIN V17 [get_ports {uo_out[4]}]
set_property PACKAGE_PIN V18 [get_ports {uo_out[5]}]
set_property PACKAGE_PIN W14 [get_ports {uo_out[6]}]
set_property PACKAGE_PIN Y14 [get_ports {uo_out[7]}]

# ------------------------------------------------------------------ uio
set_property PACKAGE_PIN V16 [get_ports {uio[0]}]
set_property PACKAGE_PIN W16 [get_ports {uio[1]}]
set_property PACKAGE_PIN T17 [get_ports {uio[2]}]
set_property PACKAGE_PIN R18 [get_ports {uio[3]}]
set_property PACKAGE_PIN V12 [get_ports {uio[4]}]
set_property PACKAGE_PIN W13 [get_ports {uio[5]}]
set_property PACKAGE_PIN T14 [get_ports {uio[6]}]
set_property PACKAGE_PIN T15 [get_ports {uio[7]}]

# ------------------------------------------------------------------ io
set_property IOSTANDARD LVCMOS33 [get_ports {ui_in[*]}]
set_property IOSTANDARD LVCMOS33 [get_ports {uo_out[*]}]
set_property IOSTANDARD LVCMOS33 [get_ports {uio[*]}]
set_property DRIVE 8 [get_ports {uo_out[*]}]
set_property DRIVE 8 [get_ports {uio[*]}]

# The host SPI, engine pins and board reset are asynchronous to clk50: the
# host SPI slave resynchronises CS/SCLK/MOSI with 3 flops, the engines
# sample their pins with 2-flop synchronisers, and the reset is asynchronous
# by design. Constraining them with a finite input delay is therefore not
# meaningful; cut the input paths instead and keep the timing budget for the
# synchronous logic. Outputs still get a real budget because they leave the
# device: 5 ns for trace plus the far end's setup at <=6 MHz.
set_false_path -from [get_ports {ui_in[*]}]
set_false_path -from [get_ports {uio[*]}]
set_output_delay -clock clk50 2.000 [get_ports {uo_out[*]}]
set_output_delay -clock clk50 2.000 [get_ports {uio[*]}]
