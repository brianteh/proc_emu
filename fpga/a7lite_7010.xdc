# A7-Lite (XC7Z010-CLG400) constraints for the protocol-emulator bench.
#
# Pin map comes from fpga_board/7010/A7_LITE_GPIO.xlsx (GPIO1 header) and
# A7_lite.xdc (clock / keys / LEDs). Header positions 11-12 (5 V, GND) and
# 29-30 (3.3 V, GND) are power and are skipped; every signal below is a
# single-ended LVCMOS33 use of a GPIO1 pin. Set the VCCIO_A jumper (header
# pin 41) to 3.3 V.
#
#   TT signal      board pin   header signal
#   ui_in[0]       F13         GPIO1_0P    host CS
#   ui_in[1]       F14         GPIO1_0N    host SCLK
#   ui_in[2]       E13         GPIO1_1P    host MOSI
#   ui_in[3]       E14         GPIO1_1N
#   ui_in[4]       D14         GPIO1_2P
#   ui_in[5]       D15         GPIO1_2N
#   ui_in[6]       E16         GPIO1_3P    UART RX in the demo programs
#   ui_in[7]       D16         GPIO1_3N
#   uo_out[0]      D17         GPIO1_4P    host MISO
#   uo_out[1]      C17         GPIO1_4N
#   uo_out[2]      C13         GPIO1_5P
#   uo_out[3]      B13         GPIO1_5N
#   uo_out[4]      A13         GPIO1_6P
#   uo_out[5]      A14         GPIO1_6N
#   uo_out[6]      C14         GPIO1_7P
#   uo_out[7]      C15         GPIO1_7N
#   uio[0]         A15         GPIO1_8P
#   uio[1]         A16         GPIO1_8N
#   uio[2]         B15         GPIO1_9P
#   uio[3]         B16         GPIO1_9N    UART TX in the demo programs
#   uio[4]         F16         GPIO1_10P
#   uio[5]         E17         GPIO1_10N
#   uio[6]         A18         GPIO1_11P
#   uio[7]         A19         GPIO1_11N

# ---------------------------------------------------------------- device
set_property CFGBVS VCCO [current_design]
set_property CONFIG_VOLTAGE 3.3 [current_design]

# ---------------------------------------------------------------- clock
set_property PACKAGE_PIN J19 [get_ports clk50]
set_property IOSTANDARD LVCMOS33 [get_ports clk50]
create_clock -period 20.000 -name clk50 [get_ports clk50]

# ---------------------------------------------------------------- reset
set_property PACKAGE_PIN AA1 [get_ports rst_btn_n]
set_property IOSTANDARD LVCMOS33 [get_ports rst_btn_n]
set_property PULLUP true [get_ports rst_btn_n]

# ---------------------------------------------------------------- leds
set_property PACKAGE_PIN M18 [get_ports led_heartbeat]
set_property IOSTANDARD LVCMOS33 [get_ports led_heartbeat]
set_property DRIVE 8 [get_ports led_heartbeat]

# -------------------------------------------------------------- ui_in
set_property PACKAGE_PIN F13 [get_ports {ui_in[0]}]
set_property PACKAGE_PIN F14 [get_ports {ui_in[1]}]
set_property PACKAGE_PIN E13 [get_ports {ui_in[2]}]
set_property PACKAGE_PIN E14 [get_ports {ui_in[3]}]
set_property PACKAGE_PIN D14 [get_ports {ui_in[4]}]
set_property PACKAGE_PIN D15 [get_ports {ui_in[5]}]
set_property PACKAGE_PIN E16 [get_ports {ui_in[6]}]
set_property PACKAGE_PIN D16 [get_ports {ui_in[7]}]

# -------------------------------------------------------------- uo_out
set_property PACKAGE_PIN D17 [get_ports {uo_out[0]}]
set_property PACKAGE_PIN C17 [get_ports {uo_out[1]}]
set_property PACKAGE_PIN C13 [get_ports {uo_out[2]}]
set_property PACKAGE_PIN B13 [get_ports {uo_out[3]}]
set_property PACKAGE_PIN A13 [get_ports {uo_out[4]}]
set_property PACKAGE_PIN A14 [get_ports {uo_out[5]}]
set_property PACKAGE_PIN C14 [get_ports {uo_out[6]}]
set_property PACKAGE_PIN C15 [get_ports {uo_out[7]}]

# ------------------------------------------------------------------ uio
set_property PACKAGE_PIN A15 [get_ports {uio[0]}]
set_property PACKAGE_PIN A16 [get_ports {uio[1]}]
set_property PACKAGE_PIN B15 [get_ports {uio[2]}]
set_property PACKAGE_PIN B16 [get_ports {uio[3]}]
set_property PACKAGE_PIN F16 [get_ports {uio[4]}]
set_property PACKAGE_PIN E17 [get_ports {uio[5]}]
set_property PACKAGE_PIN A18 [get_ports {uio[6]}]
set_property PACKAGE_PIN A19 [get_ports {uio[7]}]

# ------------------------------------------------------------------ io
set_property IOSTANDARD LVCMOS33 [get_ports {ui_in[*]}]
set_property IOSTANDARD LVCMOS33 [get_ports {uo_out[*]}]
set_property IOSTANDARD LVCMOS33 [get_ports {uio[*]}]
set_property DRIVE 8 [get_ports {uo_out[*]}]
set_property DRIVE 8 [get_ports {uio[*]}]

# The host SPI and the engine pins are asynchronous to clk50 by design: the
# host SPI slave resynchronises CS/SCLK/MOSI with 3 flops and the engines
# sample line state with 2-flop synchronisers. Constrain the interface
# loosely (10 ns = half a 50 MHz period) so nothing is left unconstrained.
set_input_delay  -clock clk50 10.000 [get_ports {ui_in[*]}]
set_input_delay  -clock clk50 10.000 [get_ports {uio[*]}]
set_output_delay -clock clk50 10.000 [get_ports {uo_out[*]}]
set_output_delay -clock clk50 10.000 [get_ports {uio[*]}]
