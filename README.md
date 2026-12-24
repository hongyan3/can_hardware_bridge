# CAN Hardware Bridge

A Python library for discovering and using Vector, TOSUN, and ZLG CAN adapters
through a common interface. It loads the vendor SDK DLLs directly and exposes
channel discovery, classic CAN and CAN FD frames, and batch reception.

面向多厂商 CAN 适配器的 Python 库，提供设备扫描、通道管理、报文发送和批量接收。

## Requirements and release status

- Windows x64 and 64-bit Python 3.10 or later. The local wheel has been tested
  with CPython 3.11.
- The Windows device driver required by your adapter.
- The local wheel includes the user-space vendor SDK DLLs. The project's public
  distribution is pending verification of the applicable redistribution terms.

| Backend | Provider key | Hardware verification |
| --- | --- | --- |
| Vector | `vector` | The local wheel loaded the SDK and completed enumeration. Hardware was unavailable for this build check. |
| TOSUN | `tosun` | TC1034 enumeration, channel open and reopen, and classic CAN send and receive were verified. |
| ZLG | `zlg` | USBCANFD-400U enumeration, four-channel classic CAN and CAN FD initialization, and classic CAN send and receive were verified. |

End-to-end CAN FD with BRS and USB unplug/replug recovery still need hardware verification for the published package.

## Install from the source checkout

```powershell
python -m pip install .
```

Pass the matching vendor SDK directory with `sdk_path` when using this install.
See [GitHub source preview](docs/github-source-release.md) for release scope.

## Install an internal bundled wheel

```powershell
python -m pip install .\dist\can_hardware_bridge-0.1.2-py3-none-win_amd64.whl
```

No package-specific environment variables are needed for bundled SDKs. To use an
alternate SDK installation, pass its directory as
`open_provider("zlg", sdk_path=r"C:\SDKs\zlgcan_x64")`.

## Scan all available adapters

```python
from can_hardware_bridge import CanManager

manager = CanManager()
scan = manager.scan()
for status in scan.provider_statuses:
    print(status.provider_id, status.state.value, status.channel_count)

for port in scan.channels:
    print(port.physical_id, port.display_name)
```

Select the displayed physical channel that matches your wiring, then call
`manager.open_channel(physical_id, bitrate_kbps=500, fd_enabled=False)`.
The returned port is already open. Use `receive_batch()`, `send(frame)` and
`close()`, or use the port as a context manager. You can also pass the
`PhysicalCanChannel` record itself. The single-vendor API below is useful for
targeted diagnostics.

## Discover an adapter from one vendor

```python
from can_hardware_bridge import open_provider

provider = open_provider("zlg")

for channel in provider.discover_channels():
    print(channel.physical_id, channel.display_name, channel.supports_fd)
```

Select the physical ID for the intended adapter and channel. Keep the provider
instance that performed discovery when creating the channel.

## Receive and send frames

The example below reads one batch. Use the bitrate and physical channel that match
the connected bus. Run the optional send function on an isolated test bus or with
a frame approved for the connected equipment.

```python
from can_hardware_bridge import CanFrame, open_provider


def send_example(channel):
    # Example for an isolated test bus.
    channel.send(
        CanFrame(
            arbitration_id=0x123,
            data=bytes.fromhex("01 02 03 04 05 06 07 08"),
            is_fd=False,
        )
    )


provider = open_provider("zlg")
channels = provider.discover_channels()
if not channels:
    raise SystemExit("Connect a ZLG adapter and check its Windows device driver.")

# Set this to the physical ID printed by the discovery example.
physical_id = "zlg:YOUR_SERIAL_NUMBER:0"
channel = provider.create_channel(
    physical_id=physical_id,
    bitrate_kbps=500,
    data_bitrate_kbps=2000,
    fd_enabled=True,
)

with channel:
    for frame in channel.receive_batch():
        if frame.error is not None:
            print("CAN error", frame.error.display_key)
        else:
            print(frame.direction.value, hex(frame.arbitration_id), frame.data.hex())
```

`fd_enabled=True` enables CAN FD on the channel. Use `is_fd=False` for a classic
CAN frame on that channel or `is_fd=True` for CAN FD. Set
`bitrate_switch=True` only on a CAN FD frame to enable BRS. Bitrate arguments
are in kbps.

`send()` returning successfully means the vendor API accepted the request.
Use a hardware transmit echo where available or a second bus participant to
verify on-bus transmission. Use a peer response to verify the equipment acted
on the frame. An empty batch means that no frames were available on that read.
An explicit `CanChannelDisconnectedError` indicates the channel handle is no
longer usable. Rediscover the adapter and reopen the channel before resuming I/O.

## Build from source

Place the matching x64 SDK files under `src/can_hardware_bridge/drivers` and
keep each SDK's supporting files together.

| Directory | Main DLL | Supporting files |
| --- | --- | --- |
| `vector/` | `vxlapi64.dll` | Files required by the matching Vector XL Driver Library |
| `tosun/` | `libTSCAN.dll` | Companion DLLs from the same TOSUN SDK |
| `zlg/` | `zlgcan.dll` | Original `kerneldlls/` tree, including device configuration files |

```powershell
$env:CAN_BRIDGE_BUNDLE_SDK = "1"
uv build --wheel
Remove-Item Env:CAN_BRIDGE_BUNDLE_SDK
$env:PYTHONPATH = "src"
python -m unittest discover -s tests -v
```

Before releasing a new wheel, install it into a fresh Windows x64 environment
and test discovery without SDK path overrides. Verify the recorded hardware
configurations against that exact wheel.

## Troubleshooting

- **The SDK fails to load.** Check that Python is 64-bit and that the SDK
  directory contains the DLL and all its companion files.
- **Discovery returns an empty list.** Check Windows Device Manager, the USB
  connection, and whether another application has reserved the adapter.
- **No frames arrive after opening.** Check the selected physical channel,
  bus bitrate, and whether the bus has traffic.
- **Send succeeded but the equipment did not respond.** Check classic CAN
  versus CAN FD, BRS, frame ID, and payload against the equipment protocol.

## Licensing

Vendor SDK files retain their respective licenses. Local copies are excluded
from Git. Verify the redistribution terms and include the required notices in
any public wheel. Project source is licensed under [MIT](LICENSE), copyright Zephyr.


See [Public API](docs/api.md), [SDK redistribution review](docs/redistribution.md), and [wheel acceptance](docs/wheel-acceptance.md).
