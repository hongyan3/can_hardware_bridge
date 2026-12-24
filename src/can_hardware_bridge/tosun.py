"""TOSUN CAN provider for the industrial HMI CAN abstraction.

The vendor SDK is deliberately loaded lazily: this module can be packaged and
tested on macOS/Linux, while opening or scanning a real adapter remains a
Windows-only operation.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Sequence
from ctypes import c_bool, c_char_p, c_long, c_size_t
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from types import ModuleType

from .bindings.tosun import (
    _BITRATE_SWITCH_FLAG,
    _EXTENDED_FLAG,
    _FD_FLAG,
    _RX_TX_FLAG,
    _error_text,
    _load_sdk,
)
from .common import (
    can_dlc_to_length,
    can_length_to_dlc,
    make_error_frame,
    serialized_io,
    validate_can_identifier,
)
from .errors import (
    CanChannelBusyError,
    CanChannelDisconnectedError,
    CanDriverError,
    CanDriverErrorKind,
)
from .interfaces import CanChannelPort, ChannelLifecycle
from .models import (
    CanDirection,
    CanErrorKind,
    CanFrame,
    CanTimestampSource,
    CanVendorClock,
    PhysicalCanChannel,
)

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class _Connection:
    handle: c_size_t
    owns_handle: bool
    references: int = 0


class TosunCanProvider:
    """Discover TOSUN adapters and create one channel handle per mapping."""

    provider_id = "tosun"
    display_name = "TOSUN CAN"

    def __init__(
        self,
        *,
        sdk_directory: Path | None = None,
        sdk_loader: Callable[[], ModuleType] | None = None,
    ) -> None:
        self._sdk_loader = sdk_loader or (lambda: _load_sdk(sdk_directory))
        self._lock = threading.RLock()
        self._connections: dict[str, _Connection] = {}
        self._channels: dict[str, PhysicalCanChannel] = {}

    def discover_channels(self) -> Sequence[PhysicalCanChannel]:
        sdk = self._sdk_loader()
        device_count = c_long(0)
        self._check(sdk, sdk.tscan_scan_devices(device_count), "扫描 TOSUN CAN 设备")
        discovered: list[PhysicalCanChannel] = []
        for device_index in range(device_count.value):
            manufacturer = c_char_p()
            product = c_char_p()
            serial = c_char_p()
            self._check(
                sdk,
                sdk.tscan_get_device_info(device_index, manufacturer, product, serial),
                f"读取第 {device_index + 1} 个 TOSUN 设备信息",
            )
            if not serial.value:
                continue
            serial_number = serial.value.decode(errors="replace")
            product_name = product.value.decode(errors="replace") if product.value else "TOSUN"
            with self._lock:
                connection = self._connections.get(serial_number)
                if connection is not None:
                    # Hold a provider reference throughout the SDK call so a
                    # concurrent channel close cannot disconnect this handle.
                    connection.references += 1
            # The TOSUN SDK does not provide a second valid handle when this
            # process already owns the device.  Reuse that handle for scanning
            # instead of treating the SDK's "already connected" return code
            # as a successful temporary connection.
            owns_temporary_handle = False
            if connection is not None:
                handle = connection.handle
            else:
                handle, owns_temporary_handle = self._temporary_connect(
                    sdk, serial.value, serial_number
                )
            try:
                count = c_long(0)
                self._check(
                    sdk,
                    sdk.tscan_get_can_channel_count(handle.value, count, c_bool(False)),
                    f"读取 {serial_number} 的 CAN 通道数",
                )
            finally:
                if connection is not None:
                    self._release(serial_number)
                elif owns_temporary_handle:
                    # Small delay before disconnect to allow SDK internal operations to complete.
                    time.sleep(0.01)
                    sdk.tsapp_disconnect_by_handle(handle.value)
            for channel_index in range(count.value):
                physical_id = f"tosun:{serial_number}:{channel_index}"
                discovered.append(
                    PhysicalCanChannel(
                        physical_id=physical_id,
                        provider_id=self.provider_id,
                        provider_name=self.display_name,
                        display_name=f"{product_name} / {serial_number} / CAN {channel_index + 1}",
                        serial_number=serial_number,
                        channel_index=channel_index,
                        supports_fd=True,
                        device_model=product_name,
                    )
                )
        with self._lock:
            self._channels = {item.physical_id: item for item in discovered}
        return tuple(discovered)

    def create_channel(
        self,
        *,
        physical_id: str,
        bitrate_kbps: int,
        data_bitrate_kbps: int,
        fd_enabled: bool,
    ) -> CanChannelPort:
        with self._lock:
            physical = self._channels.get(physical_id)
        if physical is None:
            raise ValueError(f"未发现 TOSUN 物理通道：{physical_id}")
        if fd_enabled and not physical.supports_fd:
            raise ValueError(f"物理通道不支持 CAN FD：{physical_id}")
        return TosunCanChannel(
            provider=self,
            physical=physical,
            bitrate_kbps=bitrate_kbps,
            data_bitrate_kbps=data_bitrate_kbps,
            fd_enabled=fd_enabled,
        )

    def _acquire(self, serial_number: str) -> tuple[ModuleType, c_size_t]:
        sdk = self._sdk_loader()
        with self._lock:
            connection = self._connections.get(serial_number)
            if connection is None:
                handle, owns_handle = self._temporary_connect(
                    sdk, serial_number.encode(), serial_number
                )
                connection = _Connection(handle, owns_handle)
                self._connections[serial_number] = connection
            connection.references += 1
            return sdk, connection.handle

    def _release(self, serial_number: str) -> None:
        with self._lock:
            connection = self._connections.get(serial_number)
            if connection is None:
                return
            connection.references -= 1
            if connection.references > 0:
                return
            self._connections.pop(serial_number, None)
        if not connection.owns_handle:
            return
        sdk = self._sdk_loader()
        try:
            self._check(
                sdk,
                sdk.tsapp_disconnect_by_handle(connection.handle.value),
                "断开 TOSUN 设备",
            )
        except Exception:
            # The handle may already have been invalidated by a USB/SDK
            # reset.  It has been removed from our registry above, so a later
            # open will establish or borrow a fresh handle.
            logger.warning(
                "断开 TOSUN 设备句柄失败（句柄可能已失效）: %s",
                connection.handle.value,
                exc_info=True,
            )

    @staticmethod
    def _temporary_connect(sdk: ModuleType, serial: bytes, label: str) -> tuple[c_size_t, bool]:
        handle = c_size_t(0)
        code = sdk.tsapp_connect(serial, handle)
        if code == 0:
            return handle, True
        if code == 5 and handle.value:
            # The SDK already owns the HID device and returns its valid
            # existing handle.  It must be borrowed, not disconnected by us.
            return handle, False
        if code == 5:
            raise CanChannelBusyError(
                f"连接 TOSUN 设备 {label} 失败：HID 已被其他进程占用",
                vendor="tosun",
                operation="connect",
                vendor_code=code,
            )
        if code != 0:
            TosunCanProvider._check(sdk, code, f"连接 TOSUN 设备 {label}")
        raise AssertionError("unreachable")

    @staticmethod
    def _check(
        sdk: ModuleType,
        code: int | None,
        action: str,
        kind: CanDriverErrorKind = CanDriverErrorKind.OPERATION_FAILED,
    ) -> None:
        if code in {None, 0}:
            return
        error = f"{action}失败：{_error_text(sdk, code)}"
        if code == 57:
            raise CanChannelDisconnectedError(
                error, vendor="tosun", operation=action, vendor_code=code
            )
        raise CanDriverError(error, kind=kind, vendor="tosun", operation=action, vendor_code=code)


class TosunCanChannel(ChannelLifecycle):
    """One TOSUN physical channel; all methods are called in the CAN worker thread."""

    reports_tx_echo = True

    def __init__(
        self,
        *,
        provider: TosunCanProvider,
        physical: PhysicalCanChannel,
        bitrate_kbps: int,
        data_bitrate_kbps: int,
        fd_enabled: bool,
    ) -> None:
        self._provider = provider
        self._io_lock = threading.RLock()
        self._physical = physical
        self._bitrate_kbps = bitrate_kbps
        self._data_bitrate_kbps = data_bitrate_kbps
        self._fd_enabled = fd_enabled
        self._sdk: ModuleType | None = None
        self._handle: c_size_t | None = None
        self._opened = False
        self._sequence = 0

    @property
    def physical_id(self) -> str:
        return self._physical.physical_id

    @serialized_io
    def open(self) -> None:
        if self._opened:
            return
        sdk, handle = self._provider._acquire(self._physical.serial_number)
        try:
            TosunCanProvider._check(
                sdk,
                sdk.tsapp_configure_baudrate_canfd(
                    handle,
                    self._physical.channel_index,
                    self._bitrate_kbps,
                    self._data_bitrate_kbps,
                    int(self._fd_enabled),
                    0,
                    1,
                ),
                f"配置 {self.physical_id} 波特率",
            )
            TosunCanProvider._check(
                sdk,
                sdk.tsfifo_clear_canfd_receive_buffers(handle, self._physical.channel_index),
                f"清空 {self.physical_id} 接收缓冲",
            )
        except Exception:
            self._provider._release(self._physical.serial_number)
            raise
        self._sdk = sdk
        self._handle = handle
        self._opened = True

    @serialized_io
    def close(self) -> None:
        if not self._opened:
            return
        assert self._sdk is not None and self._handle is not None
        try:
            self._sdk.tsfifo_clear_canfd_receive_buffers(self._handle, self._physical.channel_index)
        finally:
            self._provider._release(self._physical.serial_number)
            self._sdk = None
            self._handle = None
            self._opened = False

    @serialized_io
    def receive_batch(self) -> Sequence[CanFrame]:
        if not self._opened or self._sdk is None or self._handle is None:
            raise CanChannelDisconnectedError(
                f"TOSUN 通道未打开：{self.physical_id}",
                kind=CanDriverErrorKind.CHANNEL_CLOSED,
                vendor="tosun",
            )
        buffer_size = 100
        buffer = (self._sdk.TLIBCANFD * buffer_size)()
        count = self._sdk.s32(buffer_size)
        code = self._sdk.tsfifo_receive_canfd_msgs(
            self._handle,
            buffer,
            count,
            self._physical.channel_index,
            self._sdk.READ_TX_RX_DEF.TX_RX_MESSAGES,
        )
        TosunCanProvider._check(self._sdk, code, f"读取 {self.physical_id} CAN 报文")
        received_at = datetime.now(timezone.utc)
        monotonic_ns = time.monotonic_ns()
        frames: list[CanFrame] = []
        for index in range(min(count.value, buffer_size)):
            message = buffer[index]
            raw_identifier = int(message.FIdentifier)
            vendor_timestamp = getattr(message, "FTimeUs", None)
            if vendor_timestamp is not None:
                vendor_timestamp = int(vendor_timestamp) * 1000
            if raw_identifier == -1 or message.FProperties & 0x80:
                # TOSUN reports an ACK error with FIdentifier == -1.  It is
                # a bus diagnostic, not a valid CAN arbitration ID.
                self._sequence += 1
                frames.append(
                    make_error_frame(
                        physical_channel=self.physical_id,
                        direction=CanDirection.TX,
                        error_kinds=(
                            CanErrorKind.ACK if raw_identifier == -1 else CanErrorKind.UNKNOWN,
                        ),
                        vendor_code=raw_identifier,
                        vendor_timestamp_ns=vendor_timestamp,
                        vendor_clock=CanVendorClock.TOSUN_SDK_HOST,
                        timestamp=received_at,
                        monotonic_ns=monotonic_ns,
                        sequence=self._sequence,
                    )
                )
                continue
            dlc = int(message.FDLC)
            try:
                length = can_dlc_to_length(dlc)
            except ValueError:
                continue
            properties = int(message.FProperties)
            fd_properties = int(message.FFDProperties)
            self._sequence += 1
            frames.append(
                CanFrame(
                    physical_channel=self.physical_id,
                    arbitration_id=raw_identifier,
                    data=bytes(message.FData[:length]),
                    direction=(CanDirection.TX if properties & _RX_TX_FLAG else CanDirection.RX),
                    is_extended=bool(properties & _EXTENDED_FLAG),
                    is_fd=bool(fd_properties & _FD_FLAG),
                    bitrate_switch=bool(fd_properties & _BITRATE_SWITCH_FLAG),
                    timestamp=received_at,
                    monotonic_ns=monotonic_ns,
                    sequence=self._sequence,
                    timestamp_source=CanTimestampSource.HOST_OBSERVED,
                    vendor_timestamp_ns=vendor_timestamp,
                    vendor_clock=CanVendorClock.TOSUN_SDK_HOST,
                )
            )
        return tuple(frames)

    @serialized_io
    def send(self, frame: CanFrame) -> None:
        if not self._opened or self._sdk is None or self._handle is None:
            raise CanChannelDisconnectedError(
                f"TOSUN 通道未打开：{self.physical_id}",
                kind=CanDriverErrorKind.CHANNEL_CLOSED,
                vendor="tosun",
            )
        if frame.is_error_frame:
            raise ValueError("Error frames cannot be transmitted")
        validate_can_identifier(frame.arbitration_id, frame.is_extended)
        limit = 64 if frame.is_fd else 8
        if len(frame.data) > limit:
            raise ValueError(f"CAN payload exceeds {limit} bytes")
        if frame.bitrate_switch and not frame.is_fd:
            raise ValueError("Classic CAN frames cannot enable BRS")
        if frame.is_fd and not self._fd_enabled:
            raise ValueError("当前通道未启用 CAN FD")
        message = self._sdk.TLIBCANFD()
        message.FIdxChn = self._physical.channel_index
        message.FDLC = can_length_to_dlc(len(frame.data))
        message.FIdentifier = frame.arbitration_id
        message.FProperties = _EXTENDED_FLAG if frame.is_extended else 0
        message.FFDProperties = 0
        if frame.is_fd:
            message.FFDProperties |= _FD_FLAG
        if frame.bitrate_switch:
            message.FFDProperties |= _BITRATE_SWITCH_FLAG
        for index, value in enumerate(frame.data):
            message.FData[index] = value
        code = self._sdk.tsapp_transmit_canfd_async(self._handle, message)
        TosunCanProvider._check(self._sdk, code, f"发送 {self.physical_id} CAN 报文")
