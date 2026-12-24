import unittest

from can_hardware_bridge import (
    CanDriverError,
    CanDriverErrorKind,
    CanFrame,
    CanManager,
    CanScanState,
    PhysicalCanChannel,
    open_provider,
)
from can_hardware_bridge.interfaces import ChannelLifecycle


class FakeChannel(ChannelLifecycle):
    reports_tx_echo = True

    def __init__(self, physical_id):
        self.physical_id = physical_id
        self.is_open = False
        self.frames = []

    def open(self):
        self.is_open = True

    def close(self):
        self.is_open = False

    def send(self, frame):
        if not self.is_open:
            raise AssertionError("test channel is closed")
        self.frames.append(frame)

    def receive_batch(self):
        return tuple(self.frames)


class FakeProvider:
    def __init__(self, name, channels=(), error=None):
        self.provider_id = self.display_name = name
        self.channels = channels
        self.error = error
        self.scans = 0
        self.channel_options = []

    def discover_channels(self):
        self.scans += 1
        if self.error is not None:
            raise self.error
        return self.channels

    def create_channel(self, **options):
        self.channel_options.append(options)
        return FakeChannel(options["physical_id"])


def physical(vendor, index=0, identity=None):
    return PhysicalCanChannel(
        identity or f"{vendor}:serial:{index}", vendor, vendor, vendor, "serial", index, True
    )


class CanManagerTests(unittest.TestCase):
    def test_scan_distinguishes_available_empty_and_failed(self):
        vector = FakeProvider("vector", [physical("vector", 1), physical("vector")])
        tosun = FakeProvider("tosun")
        zlg = FakeProvider(
            "zlg",
            error=CanDriverError(
                "missing dependency",
                kind=CanDriverErrorKind.SDK_LOAD,
                vendor_code=126,
                operation="load_sdk",
            ),
        )
        result = CanManager((vector, tosun, zlg)).scan()
        self.assertEqual([channel.channel_index for channel in result.channels], [0, 1])
        self.assertEqual(
            [status.state for status in result.provider_statuses],
            [CanScanState.AVAILABLE, CanScanState.EMPTY, CanScanState.FAILED],
        )
        issue = result.provider_statuses[-1].issues[0]
        self.assertEqual(
            (issue.kind, issue.operation, issue.vendor_code),
            (CanDriverErrorKind.SDK_LOAD, "load_sdk", 126),
        )
        self.assertEqual([provider.scans for provider in (vector, tosun, zlg)], [1, 1, 1])

    def test_open_from_scanned_channel_and_id_routes_to_original_provider(self):
        vector = FakeProvider("vector", [physical("vector")])
        zlg = FakeProvider("zlg", [physical("zlg")])
        manager = CanManager((vector, zlg))
        channel = manager.scan().channels[-1]
        for selected in (channel, channel.physical_id):
            port = manager.open_channel(selected, bitrate_kbps=500, fd_enabled=True)
            self.assertTrue(port.is_open)
            with port:
                frame = CanFrame(0x123, b"\x01")
                port.send(frame)
                self.assertEqual(port.receive_batch(), (frame,))
            self.assertFalse(port.is_open)
        self.assertEqual(zlg.scans, 1)
        self.assertEqual(vector.channel_options, [])
        self.assertEqual(
            zlg.channel_options,
            [
                {
                    "physical_id": channel.physical_id,
                    "bitrate_kbps": 500,
                    "data_bitrate_kbps": 2000,
                    "fd_enabled": True,
                }
            ]
            * 2,
        )

    def test_first_open_scans_and_refresh_discards_removed_channel(self):
        item = physical("tosun")
        provider = FakeProvider("tosun", [item])
        manager = CanManager((provider,))
        manager.open_channel(item.physical_id, bitrate_kbps=500).close()
        provider.channels = ()
        self.assertEqual(manager.scan().channels, ())
        with self.assertRaisesRegex(ValueError, "not found"):
            manager.open_channel(item, bitrate_kbps=500)
        self.assertEqual(provider.scans, 2)

    def test_scan_rejects_inconsistent_channels_but_keeps_valid_one(self):
        item = physical("vector")
        provider = FakeProvider("vector", [item, item, physical("tosun")])
        result = CanManager((provider,)).scan()
        self.assertEqual(result.channels, (item,))
        self.assertEqual(result.provider_statuses[0].state, CanScanState.PARTIAL)
        self.assertEqual(len(result.provider_statuses[0].issues), 2)

    def test_default_manager_creates_all_three_lazy_sdk_providers(self):
        manager = CanManager()
        self.assertEqual(tuple(manager._providers), ("vector", "tosun", "zlg"))
        self.assertEqual(open_provider("vector").provider_id, "vector")

    def test_duplicate_provider_id_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "duplicate"):
            CanManager((FakeProvider("tosun"), FakeProvider("tosun")))
