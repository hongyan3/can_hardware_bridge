"""ZLG USBCANFD-400U via the Windows ZLGCAN SDK."""

from __future__ import annotations

import ctypes as c
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from threading import RLock
from time import monotonic_ns

from .common import (
    can_dlc_to_length,
    can_length_to_dlc,
    make_error_frame,
    validate_can_identifier,
)
from .errors import CanChannelDisconnectedError, CanDriverError, CanDriverErrorKind
from .interfaces import ChannelLifecycle
from .models import (
    CanDirection,
    CanErrorKind,
    CanFrame,
    CanTimestampSource,
    CanVendorClock,
    PhysicalCanChannel,
)

_DEVICE_TYPE = 76
_EXTENDED, _REMOTE, _ERROR = 1 << 31, 1 << 30, 1 << 29
_MAX_BATCH = 256
_UINT, _HANDLE = c.c_uint32, c.c_void_p


class _DeviceInfo(c.Structure):
    _fields_ = [
        ("versions", c.c_uint16 * 5),
        ("channels", c.c_uint8),
        ("serial", c.c_char * 20),
        ("model", c.c_char * 40),
        ("reserved", c.c_uint16 * 4),
    ]


class _Init(c.Structure):
    # The 400U uses the CAN FD hardware variant for both on-wire protocols.
    _fields_ = [
        ("can_type", _UINT),
        ("acc_code", _UINT),
        ("acc_mask", _UINT),
        ("abit_timing", _UINT),
        ("dbit_timing", _UINT),
        ("brp", _UINT),
        ("filter", c.c_uint8),
        ("mode", c.c_uint8),
        ("pad", c.c_uint16),
        ("reserved", _UINT),
    ]


class _Classic(c.Structure):
    _fields_ = [
        ("can_id", _UINT),
        ("length", c.c_uint8),
        ("flags", c.c_uint8),
        ("reserved", c.c_uint8 * 2),
        ("data", c.c_uint8 * 8),
    ]


class _FD(c.Structure):
    _fields_ = [
        ("can_id", _UINT),
        ("length", c.c_uint8),
        ("flags", c.c_uint8),
        ("reserved", c.c_uint8 * 2),
        ("data", c.c_uint8 * 64),
    ]


class _RxClassic(c.Structure):
    _fields_ = [("frame", _Classic), ("timestamp", c.c_uint64)]


class _RxFD(c.Structure):
    _fields_ = [("frame", _FD), ("timestamp", c.c_uint64)]


class _TxClassic(c.Structure):
    _fields_ = [("frame", _Classic), ("mode", _UINT)]


class _TxFD(c.Structure):
    _fields_ = [("frame", _FD), ("mode", _UINT)]


def _load_sdk(directory: Path):
    try:
        return _load_native_sdk(directory)
    except (OSError, RuntimeError, AttributeError) as exc:
        raise CanDriverError(
            str(exc),
            kind=CanDriverErrorKind.SDK_LOAD,
            vendor="zlg",
            operation="load_sdk",
            vendor_code=getattr(exc, "winerror", None),
        ) from exc


def _load_native_sdk(directory: Path):
    if sys.platform != "win32":
        raise RuntimeError("ZLG USBCANFD-400U 需要 Windows SDK")
    directory = directory.resolve()
    if not (directory / "zlgcan.dll").is_file() or not (directory / "kerneldlls").is_dir():
        raise RuntimeError(f"未找到完整 ZLG SDK（zlgcan.dll 和 kerneldlls）：{directory}")
    with (
        os.add_dll_directory(str(directory)),
        os.add_dll_directory(str(directory / "kerneldlls")),
    ):
        sdk = c.WinDLL(str(directory / "zlgcan.dll"))
    signatures = {
        "OpenDevice": (_HANDLE, _UINT, _UINT, _UINT),
        "CloseDevice": (_UINT, _HANDLE),
        "GetDeviceInf": (_UINT, _HANDLE, c.POINTER(_DeviceInfo)),
        "IsDeviceOnLine": (_UINT, _HANDLE),
        "SetValue": (_UINT, _HANDLE, c.c_char_p, c.c_char_p),
        "InitCAN": (_HANDLE, _HANDLE, _UINT, c.POINTER(_Init)),
        "StartCAN": (_UINT, _HANDLE),
        "ResetCAN": (_UINT, _HANDLE),
        "GetReceiveNum": (_UINT, _HANDLE, c.c_uint8),
        "Receive": (_UINT, _HANDLE, c.POINTER(_RxClassic), _UINT, c.c_int),
        "ReceiveFD": (_UINT, _HANDLE, c.POINTER(_RxFD), _UINT, c.c_int),
        "Transmit": (_UINT, _HANDLE, c.POINTER(_TxClassic), _UINT),
        "TransmitFD": (_UINT, _HANDLE, c.POINTER(_TxFD), _UINT),
    }
    for name, (result, *args) in signatures.items():
        call = getattr(sdk, f"ZCAN_{name}")
        call.restype = result
        call.argtypes = args
    return sdk


def _check(status: int, operation: str) -> None:
    if status != 1:
        raise CanDriverError(
            f"ZLG {operation}失败（返回 {status}）",
            vendor="zlg",
            operation=operation,
            vendor_code=status,
        )


class ZlgCanProvider:
    provider_id = "zlg"
    display_name = "致远电子 ZLG CAN"

    def __init__(self, sdk_directory: Path):
        self._directory = sdk_directory
        self._sdk = None
        self._lock = RLock()
        self._devices = {}

    def _library(self):
        if self._sdk is None:
            self._sdk = _load_sdk(self._directory)
        return self._sdk

    def _scan(self):
        sdk = self._library()
        used_indices = {device[0]: handle for handle, device in self._devices.items()}
        for index in range(16):
            active = used_indices.get(index)
            if active and sdk.ZCAN_IsDeviceOnLine(active) == 3:
                continue
            handle = active or sdk.ZCAN_OpenDevice(_DEVICE_TYPE, index, 0)
            if not handle:
                break
            try:
                info = _DeviceInfo()
                if sdk.ZCAN_GetDeviceInf(handle, c.byref(info)) == 1 and info.serial:
                    yield index, handle, info
            finally:
                if not active and handle not in self._devices:
                    sdk.ZCAN_CloseDevice(handle)

    def discover_channels(self):
        with self._lock:
            return tuple(
                PhysicalCanChannel(
                    f"zlg:{serial}:{channel}",
                    self.provider_id,
                    self.display_name,
                    f"USBCANFD-400U / {serial} / CAN {channel + 1}",
                    serial,
                    channel,
                    True,
                    "USBCANFD-400U",
                )
                for _, _, info in self._scan()
                for serial in (info.serial.decode("ascii"),)
                for channel in range(info.channels)
            )

    def create_channel(self, *, physical_id, bitrate_kbps, data_bitrate_kbps, fd_enabled):
        prefix, serial, channel = physical_id.split(":")
        if prefix != self.provider_id or not serial or not channel.isdecimal() or int(channel) >= 4:
            raise ValueError(f"无效 ZLG CAN 通道：{physical_id}")
        return _Channel(
            self,
            physical_id,
            serial,
            int(channel),
            bitrate_kbps,
            data_bitrate_kbps,
            fd_enabled,
        )

    def _acquire(self, serial, channel):
        scan = self._scan()
        try:
            for index, handle, info in scan:
                if info.serial.decode("ascii") != serial or channel >= info.channels:
                    continue
                _, channels = self._devices.setdefault(handle, (index, set()))
                if channel in channels:
                    raise CanDriverError(
                        f"ZLG 通道已打开：{serial} / {channel + 1}",
                        kind=CanDriverErrorKind.BUSY,
                        vendor="zlg",
                        operation="open",
                    )
                channels.add(channel)
                return handle
        finally:
            scan.close()
        raise CanChannelDisconnectedError(
            f"未找到 ZLG 设备：{serial}", vendor="zlg", operation="open"
        )

    def _release(self, handle, channel):
        _, channels = self._devices[handle]
        channels.remove(channel)
        if not channels:
            del self._devices[handle]
            self._library().ZCAN_CloseDevice(handle)


class _Channel(ChannelLifecycle):
    reports_tx_echo = False

    def __init__(self, provider, physical_id, serial, index, bitrate, data_bitrate, fd):
        self._provider = provider
        self.physical_id = physical_id
        self._serial, self._index = serial, index
        self._bitrate, self._data_bitrate, self._fd = bitrate, data_bitrate, fd
        self._device = self._handle = None
        self._sequence = 0
        self._rx_classic = (_RxClassic * _MAX_BATCH)()
        self._rx_fd = (_RxFD * _MAX_BATCH)()

    def open(self):
        self._open(listen_only=False)

    def _open(self, *, listen_only):
        with self._provider._lock:
            if self._handle:
                return
            sdk = self._provider._library()
            device = self._provider._acquire(self._serial, self._index)
            handle = None
            try:
                options = [
                    ("protocol", int(self._fd)),
                    ("canfd_abit_baud_rate", self._bitrate * 1000),
                ]
                if self._fd:
                    options.append(("canfd_dbit_baud_rate", self._data_bitrate * 1000))
                for key, value in options:
                    path = f"{self._index}/{key}".encode("ascii")
                    _check(sdk.ZCAN_SetValue(device, path, str(value).encode("ascii")), key)
                config = _Init(can_type=1, acc_mask=0xFFFFFFFF, mode=int(listen_only))
                handle = sdk.ZCAN_InitCAN(device, self._index, c.byref(config))
                if not handle:
                    raise CanDriverError(
                        f"ZLG 初始化通道失败：{self.physical_id}",
                        vendor="zlg",
                        operation="ZCAN_InitCAN",
                        vendor_code=0,
                    )
                _check(sdk.ZCAN_StartCAN(handle), "启动通道")
            except Exception:
                if handle:
                    sdk.ZCAN_ResetCAN(handle)
                self._provider._release(device, self._index)
                raise
            self._device, self._handle = device, handle

    def close(self):
        with self._provider._lock:
            if not self._handle:
                return
            sdk = self._provider._library()
            try:
                sdk.ZCAN_ResetCAN(self._handle)
            finally:
                device = self._device
                self._handle = self._device = None
                self._provider._release(device, self._index)

    def _require_open(self):
        if not self._handle:
            raise CanChannelDisconnectedError(
                f"ZLG 通道未打开：{self.physical_id}",
                kind=CanDriverErrorKind.CHANNEL_CLOSED,
                vendor="zlg",
            )
        return self._provider._library()

    def _check_online(self, sdk, *, operation="ZCAN_IsDeviceOnLine", vendor_code=3):
        if sdk.ZCAN_IsDeviceOnLine(self._device) == 3:
            raise CanChannelDisconnectedError(
                f"ZLG 设备已离线：{self.physical_id}",
                vendor="zlg",
                operation=operation,
                vendor_code=vendor_code,
            )

    def receive_batch(self):
        with self._provider._lock:
            sdk = self._require_open()
            received = []
            for is_fd, buffer, receive in (
                (False, self._rx_classic, sdk.ZCAN_Receive),
                (True, self._rx_fd, sdk.ZCAN_ReceiveFD),
            ):
                if is_fd and not self._fd:
                    continue
                pending = sdk.ZCAN_GetReceiveNum(self._handle, int(is_fd))
                if pending == 0xFFFFFFFF:
                    self._check_online(sdk, operation="ZCAN_GetReceiveNum", vendor_code=pending)
                    raise CanDriverError(
                        "ZLG 查询接收队列失败",
                        vendor="zlg",
                        operation="ZCAN_GetReceiveNum",
                        vendor_code=pending,
                    )
                if pending:
                    limit = min(pending, _MAX_BATCH)
                    count = receive(self._handle, buffer, limit, 0)
                    if count > limit:
                        self._check_online(
                            sdk,
                            operation="ZCAN_ReceiveFD" if is_fd else "ZCAN_Receive",
                            vendor_code=count,
                        )
                        raise CanDriverError(
                            "ZLG 批量接收返回无效计数",
                            vendor="zlg",
                            operation="ZCAN_ReceiveFD" if is_fd else "ZCAN_Receive",
                            vendor_code=count,
                        )
                    received.extend(
                        (buffer[index].timestamp, is_fd, buffer[index].frame)
                        for index in range(count)
                    )
            if not received:
                self._check_online(sdk)
            received.sort(key=lambda item: item[0])
            observed_at, observed_ns = datetime.now(timezone.utc), monotonic_ns()
            return tuple(
                self._decode(is_fd, frame, timestamp, observed_at, observed_ns)
                for timestamp, is_fd, frame in received
            )

    def _decode(self, is_fd, frame, timestamp_us, observed_at, observed_ns):
        self._sequence += 1
        fields = dict(
            physical_channel=self.physical_id,
            direction=CanDirection.RX,
            timestamp=observed_at,
            monotonic_ns=observed_ns,
            vendor_timestamp_ns=timestamp_us * 1000,
            vendor_clock=CanVendorClock.ZLG_SDK,
            sequence=self._sequence,
        )
        if frame.can_id & _ERROR:
            return make_error_frame(
                **fields,
                error_kinds=(CanErrorKind.BUS,),
                vendor_code=frame.can_id & 0x1FFFFFFF,
            )
        return CanFrame(
            **fields,
            timestamp_source=CanTimestampSource.HOST_OBSERVED,
            arbitration_id=frame.can_id & 0x1FFFFFFF,
            data=b"" if frame.can_id & _REMOTE else bytes(frame.data[: frame.length]),
            is_extended=bool(frame.can_id & _EXTENDED),
            is_fd=is_fd,
            bitrate_switch=is_fd and bool(frame.flags & 1),
        )

    def send(self, frame):
        validate_can_identifier(frame.arbitration_id, frame.is_extended)
        if frame.error is not None or (frame.is_fd and not self._fd):
            raise ValueError("当前 ZLG 通道不支持发送此帧")
        size = len(frame.data)
        if not frame.is_fd and (size > 8 or frame.bitrate_switch):
            raise ValueError("经典 CAN 帧最多 8 字节且不支持 BRS")
        packet = _TxFD() if frame.is_fd else _TxClassic()
        packet.frame.can_id = frame.arbitration_id | (_EXTENDED if frame.is_extended else 0)
        packet.frame.length = can_dlc_to_length(can_length_to_dlc(size)) if frame.is_fd else size
        packet.frame.flags = int(frame.bitrate_switch)
        packet.frame.data[:size] = frame.data
        with self._provider._lock:
            sdk = self._require_open()
            transmit = sdk.ZCAN_TransmitFD if frame.is_fd else sdk.ZCAN_Transmit
            result = transmit(self._handle, c.byref(packet), 1)
            if result != 1:
                self._check_online(
                    sdk,
                    operation="ZCAN_TransmitFD" if frame.is_fd else "ZCAN_Transmit",
                    vendor_code=result,
                )
                raise CanDriverError(
                    f"ZLG 发送失败（返回 {result}）",
                    kind=CanDriverErrorKind.TX_REJECTED,
                    vendor="zlg",
                    operation="ZCAN_TransmitFD" if frame.is_fd else "ZCAN_Transmit",
                    vendor_code=result,
                )
