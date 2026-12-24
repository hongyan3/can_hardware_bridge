"""Standalone Vector XL Driver Library transport.

The Vector SDK is loaded lazily and only on Windows.  A provider owns the XL
driver lifetime while each physical channel owns an XL port; this permits several
physical channels to use one VN device without one channel closing the global
driver underneath another.
"""

from __future__ import annotations

import ctypes
import logging
import re
import threading
import time
from collections.abc import Callable, Sequence
from datetime import datetime, timezone
from pathlib import Path

from .bindings.vector import (
    _VECTOR_ERROR_BITS,
    _XL_ACTIVATE_RESET_CLOCK,
    _XL_BUS_ACTIVE_CAP_CAN,
    _XL_BUS_OFF,
    _XL_BUS_TYPE_CAN,
    _XL_CAN_EV_TAG_CHIP_STATE,
    _XL_CAN_EV_TAG_RX_ERROR,
    _XL_CAN_EV_TAG_RX_OK,
    _XL_CAN_EV_TAG_TX_ERROR,
    _XL_CAN_EV_TAG_TX_MSG,
    _XL_CAN_EXT_MSG_ID,
    _XL_CAN_MSG_FLAG_ERROR_FRAME,
    _XL_CAN_RXMSG_FLAG_BRS,
    _XL_CAN_RXMSG_FLAG_EDL,
    _XL_CAN_RXMSG_FLAG_EF,
    _XL_CAN_TXMSG_FLAG_BRS,
    _XL_CAN_TXMSG_FLAG_EDL,
    _XL_CANFD_BOSCH,
    _XL_CANFD_ISO,
    _XL_ERR_QUEUE_IS_EMPTY,
    _XL_HWTYPE_VIRTUAL,
    _XL_INTERFACE_CLASSIC,
    _XL_INTERFACE_FD,
    _XL_RECEIVE_MSG,
    _XL_TRANSMIT_MSG,
    VectorCanError,
    _VectorPhysicalChannel,
    _VectorXlApi,
    _XlCanFdConfig,
    _XlCanRxEvent,
    _XlCanTxEvent,
    _XlEvent,
)
from .common import (
    can_dlc_to_length,
    can_length_to_dlc,
    make_error_frame,
    serialized_io,
    validate_can_identifier,
)
from .errors import CanChannelDisconnectedError, CanDriverError, CanDriverErrorKind
from .interfaces import CanChannelPort, ChannelLifecycle
from .models import (
    CanDirection,
    CanErrorInfo,
    CanErrorKind,
    CanFrame,
    CanTimestampSource,
    CanVendorClock,
    PhysicalCanChannel,
)

logger = logging.getLogger(__name__)


class VectorCanProvider:
    """Discover Vector hardware and create vendor-neutral CAN channel ports."""

    provider_id = "vector"
    display_name = "Vector CAN"

    def __init__(
        self,
        api_loader: Callable[[], _VectorXlApi] | None = None,
        *,
        dll_path: Path | None = None,
        application_name: str = "can_transport",
    ) -> None:
        self._application_name = application_name.encode("ascii")
        if (
            not self._application_name
            or len(self._application_name) > 31
            or b"\0" in self._application_name
        ):
            raise ValueError("Vector application_name must be 1-31 ASCII bytes without NUL")
        self._api_loader = api_loader or (lambda: _VectorXlApi.load(dll_path))
        self._lock = threading.RLock()
        self._api: _VectorXlApi | None = None
        self._driver_references = 0
        self._channels: dict[str, _VectorPhysicalChannel] = {}

    def discover_channels(self) -> Sequence[PhysicalCanChannel]:
        api = self._acquire_driver()
        try:
            discovered: list[_VectorPhysicalChannel] = []
            config = api.driver_config()
            for item in config.channels[: min(config.channel_count, len(config.channels))]:
                if not item.channel_bus_capabilities & _XL_BUS_ACTIVE_CAP_CAN:
                    continue
                if item.hardware_type == _XL_HWTYPE_VIRTUAL:
                    logger.debug(
                        "忽略 Vector Virtual CAN 通道 name=%s index=%s",
                        bytes(item.name).split(b"\0", 1)[0].decode(errors="replace"),
                        item.channel_index,
                    )
                    continue
                supports_fd = bool(item.channel_capabilities & (_XL_CANFD_BOSCH | _XL_CANFD_ISO))
                serial = str(item.serial_number)
                channel_index = int(item.channel_index)
                name = bytes(item.name).split(b"\0", 1)[0].decode(errors="replace") or "Vector"
                physical = PhysicalCanChannel(
                    physical_id=f"vector:{serial}:{channel_index}",
                    provider_id=self.provider_id,
                    provider_name=self.display_name,
                    display_name=f"{name} / {serial} / CAN {int(item.hardware_channel) + 1}",
                    serial_number=serial,
                    channel_index=channel_index,
                    supports_fd=supports_fd,
                    device_model=re.sub(
                        r"\\s+(?:CAN|LIN|FlexRay)\\s+\\d+$",
                        "",
                        name,
                        flags=re.IGNORECASE,
                    ).strip()
                    or name,
                )
                discovered.append(_VectorPhysicalChannel(physical, int(item.channel_mask)))
        finally:
            self._release_driver()
        with self._lock:
            self._channels = {item.channel.physical_id: item for item in discovered}
        return tuple(item.channel for item in discovered)

    def create_channel(
        self,
        *,
        physical_id: str,
        bitrate_kbps: int,
        data_bitrate_kbps: int,
        fd_enabled: bool,
    ) -> CanChannelPort:
        if not 10 <= bitrate_kbps <= 1_000:
            raise ValueError("Vector CAN 仲裁域波特率必须在 10–1000 kbit/s")
        if not 10 <= data_bitrate_kbps <= 8_000:
            raise ValueError("Vector CAN FD 数据域波特率必须在 10–8000 kbit/s")
        with self._lock:
            physical = self._channels.get(physical_id)
        if physical is None:
            raise ValueError(f"未发现 Vector 物理通道：{physical_id}")
        if fd_enabled and not physical.channel.supports_fd:
            raise ValueError(f"Vector 物理通道不支持 CAN FD：{physical_id}")
        return VectorCanChannel(
            self,
            physical,
            bitrate_kbps,
            data_bitrate_kbps,
            fd_enabled,
        )

    def _acquire_driver(self) -> _VectorXlApi:
        with self._lock:
            if self._api is None:
                api = self._api_loader()
                api.check(api.xlOpenDriver(), "打开 Vector XL Driver")
                self._api = api
            self._driver_references += 1
            return self._api

    def _release_driver(self) -> None:
        with self._lock:
            self._driver_references -= 1
            if self._driver_references > 0 or self._api is None:
                return
            api, self._api = self._api, None
            self._driver_references = 0
        try:
            api.check(api.xlCloseDriver(), "关闭 Vector XL Driver")
        except Exception:
            logger.warning("关闭 Vector XL Driver 失败", exc_info=True)


class VectorCanChannel(ChannelLifecycle):
    """One XL port; public I/O is serialized by the channel lock."""

    # Classic TX receipts are disabled; FD TX_OK events are not published.
    reports_tx_echo = False
    _STATE_WARNING_INTERVAL_S = 1.0

    def __init__(
        self,
        provider: VectorCanProvider,
        physical: _VectorPhysicalChannel,
        bitrate_kbps: int,
        data_bitrate_kbps: int,
        fd_enabled: bool,
    ) -> None:
        self._provider = provider
        self._io_lock = threading.RLock()
        self._physical = physical
        self._bitrate_bps = bitrate_kbps * 1000
        self._data_bitrate_bps = data_bitrate_kbps * 1000
        self._fd_enabled = fd_enabled
        self._api: _VectorXlApi | None = None
        self._port = ctypes.c_long(-1)
        self._opened = False
        self._sequence = 0
        self._last_state_warning_at = float("-inf")
        self._suppressed_state_events = 0

    @property
    def physical_id(self) -> str:
        return self._physical.channel.physical_id

    @serialized_io
    def open(self) -> None:
        if self._opened:
            return
        # The same adapter may get a different SDK channel mask after hotplug.
        # Refresh only while closed, without changing the configured physical ID.
        with self._provider._lock:
            physical = self._provider._channels.get(self.physical_id)
        if physical is not None:
            self._physical = physical
        api = self._provider._acquire_driver()
        try:
            permission = ctypes.c_uint64(self._physical.access_mask)
            api.check(
                api.xlOpenPort(
                    ctypes.byref(self._port),
                    self._provider._application_name,
                    self._physical.access_mask,
                    ctypes.byref(permission),
                    8192,
                    _XL_INTERFACE_FD if self._fd_enabled else _XL_INTERFACE_CLASSIC,
                    _XL_BUS_TYPE_CAN,
                ),
                f"打开 {self.physical_id}",
            )
            if permission.value & self._physical.access_mask:
                if self._fd_enabled:
                    self._configure_fd(api)
                else:
                    api.check(
                        api.xlCanSetChannelBitrate(
                            self._port, self._physical.access_mask, self._bitrate_bps
                        ),
                        f"配置 {self.physical_id} 波特率",
                    )
            else:
                logger.warning("%s 无总线配置权限，将使用 Vector 硬件配置", self.physical_id)
            api.check(
                api.xlCanSetChannelMode(self._port, self._physical.access_mask, 0, 0),
                f"配置 {self.physical_id} 接收模式",
            )
            api.check(
                api.xlActivateChannel(
                    self._port,
                    self._physical.access_mask,
                    _XL_BUS_TYPE_CAN,
                    _XL_ACTIVATE_RESET_CLOCK,
                ),
                f"激活 {self.physical_id}",
            )
        except Exception:
            self._close_port(api)
            self._provider._release_driver()
            raise
        self._api = api
        self._last_state_warning_at = float("-inf")
        self._suppressed_state_events = 0
        self._opened = True

    @serialized_io
    def close(self) -> None:
        if not self._opened:
            return
        assert self._api is not None
        try:
            self._close_port(self._api)
        finally:
            self._api = None
            self._opened = False
            self._provider._release_driver()

    @serialized_io
    def receive_batch(self) -> Sequence[CanFrame]:
        api = self._require_open()
        frames: list[CanFrame] = []
        for _ in range(256):
            frame = self._receive_fd(api) if self._fd_enabled else self._receive_classic(api)
            if frame is None:
                break
            frames.append(frame)
        return tuple(frames)

    @serialized_io
    def send(self, frame: CanFrame) -> None:
        api = self._require_open()
        if frame.is_error_frame:
            raise ValueError("错误帧不能发送")
        limit = 64 if frame.is_fd else 8
        if len(frame.data) > limit:
            raise ValueError(f"CAN 报文长度不能超过 {limit} 字节")
        if frame.is_fd and not self._fd_enabled:
            raise ValueError("当前通道未启用 CAN FD")
        if frame.bitrate_switch and not frame.is_fd:
            raise ValueError("Classic CAN frames cannot enable BRS")
        validate_can_identifier(frame.arbitration_id, frame.is_extended)
        try:
            if self._fd_enabled:
                self._send_fd(api, frame)
            else:
                self._send_classic(api, frame)
        except VectorCanError as exc:
            raise CanDriverError(
                str(exc),
                kind=CanDriverErrorKind.TX_REJECTED,
                vendor="vector",
                operation=exc.operation,
                vendor_code=exc.vendor_code,
            ) from exc

    def _require_open(self) -> _VectorXlApi:
        if not self._opened or self._api is None:
            raise CanChannelDisconnectedError(
                f"Vector 通道未打开：{self.physical_id}",
                kind=CanDriverErrorKind.CHANNEL_CLOSED,
                vendor="vector",
            )
        return self._api

    def _configure_fd(self, api: _VectorXlApi) -> None:
        configuration = _XlCanFdConfig()
        configuration.arbitration_bitrate = self._bitrate_bps
        configuration.data_bitrate = self._data_bitrate_bps
        (
            configuration.sjw_abr,
            configuration.tseg1_abr,
            configuration.tseg2_abr,
        ) = _bit_timing(self._bitrate_bps)
        (
            configuration.sjw_dbr,
            configuration.tseg1_dbr,
            configuration.tseg2_dbr,
        ) = _bit_timing(self._data_bitrate_bps)
        api.check(
            api.xlCanFdSetConfiguration(
                self._port, self._physical.access_mask, ctypes.byref(configuration)
            ),
            f"配置 {self.physical_id} CAN FD 波特率",
        )

    def _close_port(self, api: _VectorXlApi) -> None:
        if self._port.value < 0:
            return
        try:
            api.check(
                api.xlDeactivateChannel(self._port, self._physical.access_mask),
                f"停用 {self.physical_id}",
            )
        except Exception:
            logger.warning("停用 Vector 通道失败：%s", self.physical_id, exc_info=True)
        try:
            api.check(api.xlClosePort(self._port), f"关闭 {self.physical_id}")
        except Exception:
            logger.warning("关闭 Vector 端口失败：%s", self.physical_id, exc_info=True)
        self._port = ctypes.c_long(-1)

    def _receive_classic(self, api: _VectorXlApi) -> CanFrame | None:
        for _ in range(32):
            event = _XlEvent()
            count = ctypes.c_uint32(1)
            code = api.xlReceive(self._port, ctypes.byref(count), ctypes.byref(event))
            if code == _XL_ERR_QUEUE_IS_EMPTY:
                return None
            api.check(code, f"读取 {self.physical_id} CAN 报文")
            if event.tag != _XL_RECEIVE_MSG:
                continue
            message = event.tag_data.message
            return self._make_frame(
                identifier=int(message.identifier),
                data=bytes(message.data[: min(message.dlc, 8)]),
                direction=CanDirection.RX,
                is_fd=False,
                bitrate_switch=False,
                error=(
                    CanErrorInfo((CanErrorKind.BUS,))
                    if message.flags & _XL_CAN_MSG_FLAG_ERROR_FRAME
                    else None
                ),
                timestamp_ns=int(event.timestamp_ns),
            )
        return None

    def _receive_fd(self, api: _VectorXlApi) -> CanFrame | None:
        for _ in range(32):
            event = _XlCanRxEvent()
            code = api.xlCanReceive(self._port, ctypes.byref(event))
            if code == _XL_ERR_QUEUE_IS_EMPTY:
                return None
            api.check(code, f"读取 {self.physical_id} CAN FD 报文")
            if event.tag in {_XL_CAN_EV_TAG_RX_ERROR, _XL_CAN_EV_TAG_TX_ERROR}:
                return make_error_frame(
                    physical_channel=self.physical_id,
                    direction=(
                        CanDirection.TX if event.tag == _XL_CAN_EV_TAG_TX_ERROR else CanDirection.RX
                    ),
                    error_kinds=_vector_error_kinds(int(event.tag_data.error.error_code)),
                    vendor_code=int(event.tag_data.error.error_code),
                    timestamp=datetime.now(timezone.utc),
                    vendor_timestamp_ns=int(event.timestamp_ns),
                    vendor_clock=CanVendorClock.VECTOR_XL,
                    monotonic_ns=time.monotonic_ns(),
                    sequence=self._next_sequence(),
                )
            if event.tag == _XL_CAN_EV_TAG_CHIP_STATE:
                state = event.tag_data.chip_state
                if state.bus_status == _XL_BUS_OFF:
                    raise CanChannelDisconnectedError(
                        f"{self.physical_id} 进入 Bus-Off",
                        kind=CanDriverErrorKind.BUS_OFF,
                        vendor="vector",
                        operation="receive",
                        vendor_code=int(state.bus_status),
                    )
                now = time.monotonic()
                if now - self._last_state_warning_at < self._STATE_WARNING_INTERVAL_S:
                    self._suppressed_state_events += 1
                    continue
                logger.warning(
                    "Vector CAN 控制器状态 channel=%s bus_status=%s tx_errors=%s rx_errors=%s "
                    "suppressed_events=%s",
                    self.physical_id,
                    state.bus_status,
                    state.tx_error_counter,
                    state.rx_error_counter,
                    self._suppressed_state_events,
                )
                self._last_state_warning_at = now
                self._suppressed_state_events = 0
                continue
            if event.tag != _XL_CAN_EV_TAG_RX_OK:
                continue
            message = event.tag_data.rx_message
            try:
                length = can_dlc_to_length(message.dlc)
            except ValueError:
                continue
            return self._make_frame(
                identifier=int(message.identifier),
                data=bytes(message.data[:length]),
                direction=CanDirection.RX,
                is_fd=bool(message.flags & _XL_CAN_RXMSG_FLAG_EDL),
                bitrate_switch=bool(message.flags & _XL_CAN_RXMSG_FLAG_BRS),
                error=(
                    CanErrorInfo((CanErrorKind.BUS,))
                    if message.flags & _XL_CAN_RXMSG_FLAG_EF
                    else None
                ),
                timestamp_ns=int(event.timestamp_ns),
            )
        return None

    def _send_classic(self, api: _VectorXlApi, frame: CanFrame) -> None:
        event = _XlEvent()
        event.tag = _XL_TRANSMIT_MSG
        event.tag_data.message.identifier = frame.arbitration_id | (
            _XL_CAN_EXT_MSG_ID if frame.is_extended else 0
        )
        event.tag_data.message.flags = 0
        event.tag_data.message.dlc = len(frame.data)
        for index, value in enumerate(frame.data):
            event.tag_data.message.data[index] = value
        count = ctypes.c_uint32(1)
        api.check(
            api.xlCanTransmit(
                self._port,
                self._physical.access_mask,
                ctypes.byref(count),
                ctypes.byref(event),
            ),
            f"发送 {self.physical_id} CAN 报文",
        )

    def _send_fd(self, api: _VectorXlApi, frame: CanFrame) -> None:
        event = _XlCanTxEvent()
        event.tag = _XL_CAN_EV_TAG_TX_MSG
        event.transaction_id = 0xFFFF
        message = event.tag_data.message
        message.identifier = frame.arbitration_id | (_XL_CAN_EXT_MSG_ID if frame.is_extended else 0)
        message.flags = (_XL_CAN_TXMSG_FLAG_EDL if frame.is_fd else 0) | (
            _XL_CAN_TXMSG_FLAG_BRS if frame.bitrate_switch else 0
        )
        message.dlc = can_length_to_dlc(len(frame.data))
        for index, value in enumerate(frame.data):
            message.data[index] = value
        sent = ctypes.c_uint32(0)
        api.check(
            api.xlCanTransmitEx(
                self._port,
                self._physical.access_mask,
                1,
                ctypes.byref(sent),
                ctypes.byref(event),
            ),
            f"发送 {self.physical_id} CAN FD 报文",
        )

    def _make_frame(
        self,
        *,
        identifier: int,
        data: bytes,
        direction: CanDirection,
        is_fd: bool,
        bitrate_switch: bool,
        error: CanErrorInfo | None,
        timestamp_ns: int,
    ) -> CanFrame:
        sequence = self._next_sequence()
        monotonic_ns = time.monotonic_ns()
        return CanFrame(
            physical_channel=self.physical_id,
            arbitration_id=identifier & 0x1FFFFFFF,
            data=data,
            direction=direction,
            is_extended=bool(identifier & _XL_CAN_EXT_MSG_ID),
            is_fd=is_fd,
            bitrate_switch=bitrate_switch,
            timestamp=datetime.now(timezone.utc),
            timestamp_source=CanTimestampSource.HOST_OBSERVED,
            vendor_timestamp_ns=timestamp_ns,
            vendor_clock=CanVendorClock.VECTOR_XL,
            monotonic_ns=monotonic_ns,
            sequence=sequence,
            error=error,
        )

    def _next_sequence(self) -> int:
        self._sequence += 1
        return self._sequence


def _vector_error_kinds(error_code: int) -> tuple[CanErrorKind, ...]:
    """Map Vector bit flags to the same stable names used by all providers."""
    kinds = tuple(kind for bit, kind in _VECTOR_ERROR_BITS.items() if error_code & bit)
    return kinds or (CanErrorKind.UNKNOWN,)


def _bit_timing(bitrate: int) -> tuple[int, int, int]:
    """Vector XL timing values for supported nominal/data bitrates."""
    if bitrate <= 1_000_000:
        return 1, 14, 5
    if bitrate <= 2_000_000:
        return 1, 6, 3
    # VN16xx accepts 5 Mbit/s with an eight-quantum data bit.  The shorter
    # 1/3/1 timing used for 8 Mbit/s is rejected with XL_ERR_WRONG_PARAMETER.
    if bitrate <= 5_000_000:
        return 1, 5, 2
    return 1, 3, 1
