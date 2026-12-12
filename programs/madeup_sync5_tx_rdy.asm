; madeup_sync5_tx_rdy.asm — S5 consumer that advertises readiness on a pin.
;
; Flow-control variant 2 (the "ready line"), no RTL change:
;   * AUX is READY, not CS: high = "I can accept a byte", low = "I am busy".
;   * READY is raised BEFORE the stalling POP_TX, so when the FIFO is empty
;     the program is parked with READY high. It is dropped on the instruction
;     that claims the byte; a later SET_PINS while parked could never run.
;   * the frame is 5 bits on DATA/CLK (auto-clock), no chip-select, so the
;     third slot is free for the handshake.
;
; Compared with RX_NOT_FULL pacing this bounds in-flight data to one byte
; (stop-and-wait) but never lets the FIFOs fill.
.eng 1
.bit_period 8
.codec 0x50              ; [4]=MSB-first, [7:6]=01 auto-clock
.map DATA 8
.map CLK  9
.map AUX  10             ; READY
.map DIN  31
.map CIN  31
.map AIN  31

IDLE:   NOP_DLY  ., 0, ALWAYS, [AUX=HIGH]  ; space available
        POP_TX   ., 0                      ; stalls here with READY high
        NOP_DLY  ., 0, ALWAYS, [AUX=LOW]   ; byte claimed -> busy
        SHIFT_OUT ., 5                     ; 5 bits out, SCLK auto
        NOP_DLY  IDLE, 0, ALWAYS
