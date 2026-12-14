# sample_pump

The DFR0523 environmental/sample pump is a separate service because it is a continuous-rotation
servo, not the volume-calibrated TMC2209 main pump.

| Direction | Topic | Payload |
|---|---|---|
| in | `actuator/sample_pump` | `{"action":"set-speed","speed":-1..1}`, `{"action":"stop"}`, `{"action":"status"}` |
| out | `status/sample_pump` (retained) | `{"status":"On" \| "Off","speed":-1..1}` |
| out | `health/sample_pump` (retained, Last Will) | `online` / `offline` |

Zero speed sends a 1500 µs pulse at 50 Hz; -1 maps to 500 µs and +1 to 2500 µs. The sign-to-direction
mapping is a software convention and should be checked against the installed pump before use.

`HAL=real` requires `SAMPLE_PUMP_PWM_CHIP` and `SAMPLE_PUMP_PWM_CHANNEL` to match an enabled Rock 5B
PWM overlay. The schematic's `Pin_11` label does not provide the kernel PWM channel. The service
sends the stop pulse during graceful shutdown; a forced process kill or loss of host control is not
a hardware safety stop.
