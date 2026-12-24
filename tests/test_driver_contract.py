import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

from can_hardware_bridge import (
    CanChannelDisconnectedError,
    CanDirection,
    CanDriverError,
    CanDriverErrorKind,
    CanErrorKind,
    CanFrame,
    CanTimestampSource,
    CanVendorClock,
    open_provider,
)
from can_hardware_bridge.bindings.tosun import _CanFdFrame
from can_hardware_bridge.bindings.vector import VectorCanError, _VectorXlApi
from can_hardware_bridge.tosun import TosunCanChannel, TosunCanProvider
from can_hardware_bridge.vector import VectorCanChannel
from can_hardware_bridge.zlg import ZlgCanProvider, _Classic


class ContractTests(unittest.TestCase):
    def test_error_code_is_kept_and_closed_channel_is_compatible(self):
        err = VectorCanError("xlReceive", 23, "device rejected request")
        self.assertEqual((err.vendor, err.vendor_code), ("vector", 23))
        self.assertEqual(err.kind, CanDriverErrorKind.OPERATION_FAILED)
        with self.assertRaises(CanChannelDisconnectedError) as cm:
            TosunCanProvider._check(SimpleNamespace(), 57, "receive")
        self.assertIsInstance(cm.exception, ConnectionError)
        self.assertEqual((cm.exception.vendor, cm.exception.vendor_code), ("tosun", 57))

    def test_vector_offline_is_classified_and_retains_native_status(self):
        api = object.__new__(_VectorXlApi)
        api._xl_get_error_string = lambda _code: b"hardware not present"
        with self.assertRaises(CanChannelDisconnectedError) as cm:
            api.check(129, "xlReceive")
        self.assertEqual(cm.exception.kind, CanDriverErrorKind.DISCONNECTED)
        self.assertEqual((cm.exception.vendor, cm.exception.vendor_code), ("vector", 129))

    def test_zlg_transmit_rejected_and_disconnect_preserve_original_zero(self):
        provider = ZlgCanProvider(Path("."))
        channel = provider.create_channel(
            physical_id="zlg:SERIAL:0",
            bitrate_kbps=500,
            data_bitrate_kbps=2000,
            fd_enabled=True,
        )
        channel._device = 1
        channel._handle = 2
        provider._sdk = SimpleNamespace(
            ZCAN_Transmit=lambda *_: 0,
            ZCAN_IsDeviceOnLine=lambda *_: 2,
        )
        with self.assertRaises(CanDriverError) as cm:
            channel.send(CanFrame(0x123, b""))
        self.assertEqual(cm.exception.kind, CanDriverErrorKind.TX_REJECTED)
        self.assertEqual(cm.exception.vendor_code, 0)
        provider._sdk.ZCAN_IsDeviceOnLine = lambda *_: 3
        with self.assertRaises(CanChannelDisconnectedError) as cm:
            channel.send(CanFrame(0x123, b""))
        self.assertEqual((cm.exception.operation, cm.exception.vendor_code), ("ZCAN_Transmit", 0))

    def test_missing_sdk_uses_the_same_error_category(self):
        for vendor in ("vector", "tosun", "zlg"):
            with self.subTest(vendor=vendor), self.assertRaises(CanDriverError) as cm:
                open_provider(vendor, sdk_path=Path("missing-sdk-directory")).discover_channels()
            self.assertEqual(
                (cm.exception.kind, cm.exception.vendor), (CanDriverErrorKind.SDK_LOAD, vendor)
            )

    def test_vector_uses_host_utc_and_keeps_raw_ticks(self):
        channel = object.__new__(VectorCanChannel)
        channel._physical = SimpleNamespace(channel=SimpleNamespace(physical_id="vector:0:0"))
        channel._sequence = 0
        now = datetime.now(timezone.utc)
        frame = channel._make_frame(
            identifier=1,
            data=b"",
            direction=CanDirection.RX,
            is_fd=False,
            bitrate_switch=False,
            error=None,
            timestamp_ns=123,
        )
        self.assertGreaterEqual(frame.timestamp, now)
        self.assertEqual(frame.timestamp_source, CanTimestampSource.HOST_OBSERVED)
        self.assertEqual(
            (frame.vendor_clock, frame.vendor_timestamp_ns), (CanVendorClock.VECTOR_XL, 123)
        )

    def test_tosun_preserves_ack_code_and_batch_observation_time(self):
        channel = object.__new__(TosunCanChannel)
        from threading import RLock

        channel._io_lock = RLock()
        channel._physical = SimpleNamespace(physical_id="tosun:0:0", channel_index=0)
        channel._opened, channel._handle, channel._sequence = True, 1, 0

        def receive(_handle, buffer, count, *_args):
            count.value = 2
            buffer[0].FIdentifier = -1
            buffer[0].FTimeUs = 11
            buffer[1].FIdentifier = 1
            buffer[1].FTimeUs = 12
            return 0

        import ctypes

        channel._sdk = SimpleNamespace(
            TLIBCANFD=_CanFdFrame,
            s32=ctypes.c_int32,
            READ_TX_RX_DEF=SimpleNamespace(TX_RX_MESSAGES=1),
            tsfifo_receive_canfd_msgs=receive,
        )
        first, second = channel.receive_batch()
        self.assertEqual(first.error.kinds, (CanErrorKind.ACK,))
        self.assertEqual(first.error.vendor_code, -1)
        self.assertEqual(first.monotonic_ns, second.monotonic_ns)
        self.assertEqual(first.timestamp_source, CanTimestampSource.HOST_OBSERVED)
        self.assertEqual(
            (second.vendor_clock, second.vendor_timestamp_ns),
            (CanVendorClock.TOSUN_SDK_HOST, 12_000),
        )

    def test_zlg_error_frame_keeps_sdk_clock_and_raw_mask(self):
        provider = ZlgCanProvider(Path("."))
        channel = provider.create_channel(
            physical_id="zlg:SERIAL:0",
            bitrate_kbps=500,
            data_bitrate_kbps=2000,
            fd_enabled=True,
        )
        now = datetime.now(timezone.utc)
        message = _Classic(can_id=(1 << 29) | 7)
        frame = channel._decode(False, message, 9, now, 11)
        self.assertEqual((frame.timestamp, frame.monotonic_ns), (now, 11))
        self.assertEqual(frame.timestamp_source, CanTimestampSource.HOST_OBSERVED)
        self.assertEqual(
            (frame.vendor_clock, frame.vendor_timestamp_ns), (CanVendorClock.ZLG_SDK, 9000)
        )
        self.assertEqual(frame.error.vendor_code, 7)
