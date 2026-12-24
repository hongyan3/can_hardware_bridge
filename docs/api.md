# Public API

Use `open_provider("vector" | "tosun" | "zlg", sdk_path=...)` to construct a
provider. The optional `sdk_path` is the vendor SDK directory. The optional
`application_name` applies to Vector hardware configuration. The default is
`can_hardware_bridge`.

- `CanProviderPort.discover_channels()` returns `PhysicalCanChannel` records.
  Use the physical ID from discovery with the same provider. Keep logical
  channel aliases in the calling application.
- `create_channel(...)` accepts bitrates in kbps. Opening a CAN FD channel
  permits both frame formats. Select `is_fd` and `bitrate_switch` on each
  `CanFrame`.
- A channel supports `open()`, `close()` and a context manager.
  `receive_batch()` returns zero or more `CanFrame` objects. An empty batch is
  valid. Error frames carry `CanErrorInfo`. Batch size and event ordering depend
  on the backend.
- `send()` confirms that the vendor API accepted the request. Where
  `reports_tx_echo` is true, the backend can report a TX observation in later
  batches. A successful return and a TX observation are distinct events.
## Multi-vendor discovery

`CanManager()` owns one instance each of Vector, TOSUN, and ZLG.
`CanManager(sdk_paths={"zlg": path})` overrides individual SDK directories.
`CanManager(providers=(... ,))` accepts custom providers with the same physical
channel protocol. The single-vendor `open_provider()` remains available.

```python
from can_hardware_bridge import CanManager

manager = CanManager()
result = manager.scan()

for status in result.provider_statuses:
    print(status.provider_id, status.state.value, status.channel_count)
    for issue in status.issues:
        print(issue.message, issue.vendor_code)

if result.channels:
    selected = result.channels[0]
    for channel in (selected, selected.physical_id):
        port = manager.open_channel(channel, bitrate_kbps=500, fd_enabled=False)
        try:
            frames = port.receive_batch()
        finally:
            port.close()
```

Results are immutable. Channel order is stable for display. Store
`physical_id` to restore a selection. Each provider reports `available`,
`empty`, `partial`, or `failed`. Scan issues retain native codes when the
back end reports them. A failed provider leaves the other providers'
results usable.

`open_channel` returns an already-open port and accepts a discovered
`PhysicalCanChannel` or its physical ID. It scans on first use if there is
no catalog. Call `scan()` after hardware changes to refresh the catalog.
Scanning and opening through one manager are serialized. Scanning does
not apply bitrate settings, and a port should be used and closed by its
owner. Built-in ports also support context managers.

Applications with their own logical channel lifecycle can use
`scan_providers()` with any object exposing `provider_id` and
`discover_channels()`. This returns the same result and status model
while leaving channel creation to the caller.



## Errors

Native failures raise `CanDriverError` with `kind`, `vendor`, `operation` and
`vendor_code`. Codes are returned unchanged by the SDK, or by the Windows
loader for a DLL load failure. A missing code is `None`. Codes are scoped
to the vendor and operation. Unknown failures are `OPERATION_FAILED`.

| Kind | Meaning |
| --- | --- |
| `SDK_LOAD` | Missing or incompatible SDK or a Windows loader failure |
| `CHANNEL_CLOSED` | An operation was requested on a closed channel |
| `DISCONNECTED` | The backend identified an unavailable device handle |
| `BUS_OFF` | The controller reported bus-off |
| `BUSY` | The channel or SDK is already owned |
| `TX_REJECTED` | The SDK rejected a transmit request |
| `OPERATION_FAILED` | Other native failures |

`CanChannelDisconnectedError` remains a `ConnectionError` and covers
unavailable channels and bus-off. Rediscover and reopen an affected channel
before resuming. `CanChannelBusyError` also retains `ConnectionError`
compatibility. Invalid arguments continue to raise `ValueError`.
`CanErrorInfo` describes received bus events, separately from API exceptions.
Its `vendor_code` can be a vendor error mask or sentinel. For instance
a TOSUN ACK-error event retains the original identifier `-1`.

## Timestamps

| Field | Meaning |
| --- | --- |
| `timestamp` | UTC wall-clock observation on the host for all three backends. May move with host clock adjustments. Caller-created frames use construction time by default. |
| `monotonic_ns` | Host monotonic observation time for ordering and elapsed time in the same clock domain. Multiple frames in a batch can share this value. Use `sequence` for channel order. |
| `timestamp_source` | `HOST_OBSERVED` for backend observations or `APPLICATION` for caller-created frames. |
| `vendor_timestamp_ns` | Original SDK tick value expressed in nanoseconds, or `None` if unavailable. Microsecond SDK ticks are multiplied by 1,000. |
| `vendor_clock` | `VECTOR_XL` for XL events, `TOSUN_SDK_HOST` for the SDK host-time mode currently configured, or `ZLG_SDK` for ZLG receive records. |

The vendor clock value retains the SDK timebase, may reset, and has no
guaranteed UTC epoch or cross-adapter synchronization. The SDK timestamp
applies to the event returned by the driver. Host observation can occur
later after buffering. BenchPilot's DBC, XCP and recording timing should use
the shared host clock unless explicitly aligned to a device clock.

The package-level models, port protocols, driver errors and `open_provider`
are the integration surface. Modules under `bindings` are implementation
details. This is a 0.x API.
