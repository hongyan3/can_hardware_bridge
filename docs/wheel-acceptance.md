# Windows x64 wheel acceptance

1. Build with Windows x64 Python with `CAN_BRIDGE_BUNDLE_SDK=1` and `uv build --wheel`.
2. Run `python scripts/verify_wheel.py dist/can_hardware_bridge-0.1.2-py3-none-win_amd64.whl`
   and record the SHA-256. The check covers the platform tag, native resources,
   vendor notice, archive integrity, and absence of the old Python wrapper.
3. Create a fresh Windows virtual environment and install that wheel with
   `uv pip install --no-deps --python <venv-python> <wheel>`.
   Run `<venv-python> -m unittest discover -s tests -v` and verify the import
   resolves to the virtual environment rather than the source tree.
4. On Windows with vendor system drivers installed, clear SDK-path overrides.
   Scan all three providers and record attached models, physical channels and
   errors. A successful zero-device result validates SDK loading only.
5. On an isolated bus, verify classic CAN and CAN FD with BRS using a second
   adapter. Record bidirectional frames, unplug/replug behavior and batch
   reception under load for the supported hardware list.
6. Install the same wheel into BenchPilot, run regression, then check the
   standalone build contains the same SDK resources under
   `can_hardware_bridge/drivers`. Verify hardware discovery from the EXE on a
   clean Windows system before releasing it.

## Current hardware acceptance

The TC1034 was tested on physical channel 0 at 500 kbps / 2 Mbps with the
0.1.1 bundled wheel. The application sent the authorized classic CAN wake frame
once and received one TX echo and 6,454 classic CAN RX frames. The same
five-second sample contained 30 ACK error events, preserving vendor code
`-1`. Closing and reopening the channel subsequently yielded 987 RX frames
in one second. The driver delivered host observation and raw TOSUN SDK clock
metadata on every frame examined.

Vector and ZLG SDK enumeration returned zero attached devices on this run.
Previous 400U results remain model-specific historical evidence. An isolated
CAN FD/BRS peer and a controlled physical unplug/replug exercise were not
available during this source-preview validation.
