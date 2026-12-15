# FPGA and electronics interface checklist

Do not implement `HardwareSource` until the following are confirmed with the
FPGA/electronics owner. There are deliberately no guessed addresses, register
values, frame formats or trigger semantics in this software.

This checklist is for spectrometer frame acquisition. The separate LP5814 LED
driver is implemented, but enabling it still requires verifying the Linux I2C
bus mapping and entering safe operating currents for the installed LEDs.

- [ ] Bitstream and overlay loading method, filenames and lifecycle.
- [ ] Register map: addresses, widths, access semantics and reset behavior.
- [ ] Memory map: DMA buffer address, size, layout, ownership and cache rules.
- [ ] How software triggers acquisition and detects that a frame is ready.
- [ ] Frame format: pixel count, sample width, byte order and physical units.
- [ ] Whether dark subtraction or averaging is performed in the FPGA.
- [ ] A test/debug pattern mode and its expected output.
- [ ] Expected line rate and whether it is fixed or configurable.

`HardwareSource` is the abstraction boundary for this information. Each
unresolved hardware operation is marked `TODO(interface)` in the code.

## Power

The original-generation Red Pitaya STEMlab 125-14 expects a 5 V / 2 A power
supply. Undervoltage can cause board reboots and network drops, which may look
like application or MQTT failures.
