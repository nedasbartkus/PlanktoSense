# controller.sample_pump

The DFR0523 environmental/sample pump is controlled by a 50 Hz servo signal. Use
`actuator/sample_pump` with `{"action":"set-speed","speed":-1..1}`; zero sends a 1500 µs stop pulse.
The signed speed-to-direction convention is documented in [`src/docs/services/sample_pump.md`](../../docs/services/sample_pump.md).

For `HAL=real`, set `SAMPLE_PUMP_PWM_CHIP` and `SAMPLE_PUMP_PWM_CHANNEL` to an enabled Rock 5B PWM
channel. The service sends a stop pulse during graceful shutdown.
