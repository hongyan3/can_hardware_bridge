"""Standalone Vector XL Driver Library transport.

The Vector SDK is loaded lazily and only on Windows.  A provider owns the XL
driver lifetime while each logical mapping owns an XL port; this permits several
CAN1/CAN2 mappings to use one VN device without one channel closing the global
driver underneath another.
"""

from __future__ import annotations

import ctypes
import logging
import os
from dataclasses import dataclass
from pathlib import Path

from ..errors import CanChannelDisconnectedError, CanDriverError, CanDriverErrorKind
from ..models import (
    CanErrorKind,
    PhysicalCanChannel,
)

logger = logging.getLogger(__name__)

_XL_SUCCESS = 0
_XL_ERR_QUEUE_IS_EMPTY = 10
_XL_ERR_PORT_IS_OFFLINE = 113
_XL_ERR_INVALID_PORT = 118
_XL_ERR_HW_NOT_PRESENT = 129
_XL_BUS_TYPE_CAN = 0x00000001
_XL_BUS_ACTIVE_CAP_CAN = _XL_BUS_TYPE_CAN << 16
_XL_INTERFACE_CLASSIC = 3
_XL_INTERFACE_FD = 4
_XL_ACTIVATE_RESET_CLOCK = 0x80
_XL_HWTYPE_VIRTUAL = 1
_XL_CAN_EXT_MSG_ID = 0x80000000
_XL_CAN_MSG_FLAG_REMOTE_FRAME = 0x10
_XL_CAN_MSG_FLAG_ERROR_FRAME = 0x01
_XL_RECEIVE_MSG = 1
_XL_TRANSMIT_MSG = 10
_XL_CAN_EV_TAG_RX_OK = 1024
_XL_CAN_EV_TAG_RX_ERROR = 1025
_XL_CAN_EV_TAG_TX_ERROR = 1026
_XL_CAN_EV_TAG_CHIP_STATE = 1033
_XL_CAN_EV_TAG_TX_MSG = 1088
_XL_CAN_TXMSG_FLAG_EDL = 0x01
_XL_CAN_TXMSG_FLAG_BRS = 0x02
_XL_CAN_RXMSG_FLAG_EDL = 0x01
_XL_CAN_RXMSG_FLAG_BRS = 0x02
_XL_CAN_RXMSG_FLAG_EF = 0x200
_XL_CANFD_BOSCH = 0x20000000
_XL_CANFD_ISO = 0x80000000
_XL_BUS_OFF = 2
_VECTOR_ERROR_BITS = {
    0x01: CanErrorKind.STUFF,
    0x02: CanErrorKind.FORM,
    0x04: CanErrorKind.ACK,
    0x08: CanErrorKind.BIT_RECESSIVE,
    0x10: CanErrorKind.BIT_DOMINANT,
    0x20: CanErrorKind.CRC,
    0x40: CanErrorKind.OTHER,
}


class VectorCanError(CanDriverError):
    """A Vector XL API call failed."""

    def __init__(self, action: str, code: int, detail: str = "") -> None:
        self.code = code
        text = f"{action}失败：{detail or f'错误码 {code}'}"
        super().__init__(text, vendor="vector", operation=action, vendor_code=code)


class _XlCanMessage(ctypes.Structure):
    _fields_ = [
        ("identifier", ctypes.c_uint32),
        ("flags", ctypes.c_uint16),
        ("dlc", ctypes.c_uint16),
        ("reserved_1", ctypes.c_uint64),
        ("data", ctypes.c_ubyte * 8),
        ("reserved_2", ctypes.c_uint64),
    ]


class _XlTagData(ctypes.Union):
    _fields_ = [("message", _XlCanMessage)]


class _XlEvent(ctypes.Structure):
    _fields_ = [
        ("tag", ctypes.c_ubyte),
        ("channel_index", ctypes.c_ubyte),
        ("transaction_id", ctypes.c_uint16),
        ("port_handle", ctypes.c_uint16),
        ("flags", ctypes.c_ubyte),
        ("reserved", ctypes.c_ubyte),
        ("timestamp_ns", ctypes.c_uint64),
        ("tag_data", _XlTagData),
    ]


class _XlCanRxMessage(ctypes.Structure):
    _fields_ = [
        ("identifier", ctypes.c_uint32),
        ("flags", ctypes.c_uint32),
        ("crc", ctypes.c_uint32),
        ("reserved_1", ctypes.c_ubyte * 12),
        ("total_bit_count", ctypes.c_uint16),
        ("dlc", ctypes.c_ubyte),
        ("reserved_2", ctypes.c_ubyte * 5),
        ("data", ctypes.c_ubyte * 64),
    ]


class _XlCanTxMessage(ctypes.Structure):
    _fields_ = [
        ("identifier", ctypes.c_uint32),
        ("flags", ctypes.c_uint32),
        ("dlc", ctypes.c_ubyte),
        ("reserved", ctypes.c_ubyte * 7),
        ("data", ctypes.c_ubyte * 64),
    ]


class _XlCanError(ctypes.Structure):
    _fields_ = [("error_code", ctypes.c_ubyte), ("reserved", ctypes.c_ubyte * 95)]


class _XlCanChipState(ctypes.Structure):
    _fields_ = [
        ("bus_status", ctypes.c_ubyte),
        ("tx_error_counter", ctypes.c_ubyte),
        ("rx_error_counter", ctypes.c_ubyte),
        ("reserved", ctypes.c_ubyte),
        ("reserved_2", ctypes.c_uint32),
    ]


class _XlRxTagData(ctypes.Union):
    _fields_ = [
        ("rx_message", _XlCanRxMessage),
        ("tx_message", _XlCanRxMessage),
        ("error", _XlCanError),
        ("chip_state", _XlCanChipState),
    ]


class _XlCanRxEvent(ctypes.Structure):
    _fields_ = [
        ("size", ctypes.c_int32),
        ("tag", ctypes.c_uint16),
        ("channel_index", ctypes.c_ubyte),
        ("reserved", ctypes.c_ubyte),
        ("user_handle", ctypes.c_int32),
        ("flags_chip", ctypes.c_uint16),
        ("reserved_2", ctypes.c_uint16),
        ("reserved_3", ctypes.c_uint64),
        ("timestamp_ns", ctypes.c_uint64),
        ("tag_data", _XlRxTagData),
    ]


class _XlTxTagData(ctypes.Union):
    _fields_ = [("message", _XlCanTxMessage)]


class _XlCanTxEvent(ctypes.Structure):
    _fields_ = [
        ("tag", ctypes.c_uint16),
        ("transaction_id", ctypes.c_uint16),
        ("channel_index", ctypes.c_ubyte),
        ("reserved", ctypes.c_ubyte * 3),
        ("tag_data", _XlTxTagData),
    ]


class _XlCanFdConfig(ctypes.Structure):
    _fields_ = [
        ("arbitration_bitrate", ctypes.c_uint32),
        ("sjw_abr", ctypes.c_uint32),
        ("tseg1_abr", ctypes.c_uint32),
        ("tseg2_abr", ctypes.c_uint32),
        ("data_bitrate", ctypes.c_uint32),
        ("sjw_dbr", ctypes.c_uint32),
        ("tseg1_dbr", ctypes.c_uint32),
        ("tseg2_dbr", ctypes.c_uint32),
        ("reserved", ctypes.c_ubyte),
        ("options", ctypes.c_ubyte),
        ("reserved_1", ctypes.c_ubyte * 3),
    ]


class _XlChannelConfig(ctypes.Structure):
    _pack_ = 1
    _fields_ = [
        ("name", ctypes.c_char * 32),
        ("hardware_type", ctypes.c_ubyte),
        ("hardware_index", ctypes.c_ubyte),
        ("hardware_channel", ctypes.c_ubyte),
        ("transceiver_type", ctypes.c_uint16),
        ("transceiver_state", ctypes.c_uint16),
        ("config_error", ctypes.c_uint16),
        ("channel_index", ctypes.c_ubyte),
        ("channel_mask", ctypes.c_uint64),
        ("channel_capabilities", ctypes.c_uint32),
        ("channel_bus_capabilities", ctypes.c_uint32),
        ("is_on_bus", ctypes.c_ubyte),
        ("connected_bus_type", ctypes.c_uint32),
        ("bus_params", ctypes.c_ubyte * 32),
        ("do_not_use", ctypes.c_uint32),
        ("driver_version", ctypes.c_uint32),
        ("interface_version", ctypes.c_uint32),
        ("raw_data", ctypes.c_uint32 * 10),
        ("serial_number", ctypes.c_uint32),
        ("article_number", ctypes.c_uint32),
        ("transceiver_name", ctypes.c_char * 32),
        ("special_cab_flags", ctypes.c_uint32),
        ("dominant_timeout", ctypes.c_uint32),
        ("dominant_recessive_delay", ctypes.c_ubyte),
        ("recessive_dominant_delay", ctypes.c_ubyte),
        ("connection_info", ctypes.c_ubyte),
        ("available_timestamps", ctypes.c_ubyte),
        ("minimal_supply_voltage", ctypes.c_uint16),
        ("maximal_supply_voltage", ctypes.c_uint16),
        ("maximal_bitrate", ctypes.c_uint32),
        ("fpga_core_capabilities", ctypes.c_ubyte),
        ("special_device_status", ctypes.c_ubyte),
        ("channel_bus_active_capabilities", ctypes.c_uint16),
        ("break_offset", ctypes.c_uint16),
        ("delimiter_offset", ctypes.c_uint16),
        ("reserved", ctypes.c_uint32 * 3),
    ]


class _XlDriverConfig(ctypes.Structure):
    _fields_ = [
        ("dll_version", ctypes.c_uint32),
        ("channel_count", ctypes.c_uint32),
        ("reserved", ctypes.c_uint32 * 10),
        ("channels", _XlChannelConfig * 64),
    ]


@dataclass(frozen=True, slots=True)
class _VectorPhysicalChannel:
    channel: PhysicalCanChannel
    access_mask: int


class _VectorXlApi:
    """Small, testable binding for only the XL API used by this application."""

    def __init__(self, library: ctypes.WinDLL) -> None:
        self._library = library
        self._dll_directory: object | None = None
        self._bind()

    @classmethod
    def load(cls, dll_path: Path | None = None) -> _VectorXlApi:
        if os.name != "nt":
            raise CanDriverError(
                "Vector XL CAN 驱动仅支持 Windows",
                kind=CanDriverErrorKind.SDK_LOAD,
                vendor="vector",
                operation="load_sdk",
            )
        directory_handle = None
        try:
            dll_path = dll_path or _find_vector_dll()
            directory_handle = os.add_dll_directory(str(dll_path.resolve().parent))
            api = cls(ctypes.WinDLL(str(dll_path)))
            # Keep the directory handle alive for the full SDK lifetime.
            # Windows removes it when the returned object is garbage-collected.
            api._dll_directory = directory_handle
            return api
        except (OSError, AttributeError) as exc:
            if directory_handle is not None:
                directory_handle.close()
            raise CanDriverError(
                f"加载 Vector XL Driver Library 失败：{exc}",
                kind=CanDriverErrorKind.SDK_LOAD,
                vendor="vector",
                operation="load_sdk",
                vendor_code=getattr(exc, "winerror", None),
            ) from exc
        except Exception:
            if directory_handle is not None:
                directory_handle.close()
            raise

    def _bind(self) -> None:
        self._xl_get_error_string = self._library.xlGetErrorString
        self._xl_get_error_string.argtypes = [ctypes.c_short]
        self._xl_get_error_string.restype = ctypes.c_char_p
        self._bind_call("xlOpenDriver", [], ctypes.c_short)
        self._bind_call("xlCloseDriver", [], ctypes.c_short)
        self._bind_call("xlGetDriverConfig", [ctypes.POINTER(_XlDriverConfig)], ctypes.c_short)
        self._bind_call(
            "xlOpenPort",
            [
                ctypes.POINTER(ctypes.c_long),
                ctypes.c_char_p,
                ctypes.c_uint64,
                ctypes.POINTER(ctypes.c_uint64),
                ctypes.c_uint32,
                ctypes.c_uint32,
                ctypes.c_uint32,
            ],
            ctypes.c_short,
        )
        self._bind_call("xlClosePort", [ctypes.c_long], ctypes.c_short)
        self._bind_call(
            "xlActivateChannel",
            [ctypes.c_long, ctypes.c_uint64, ctypes.c_uint32, ctypes.c_uint32],
            ctypes.c_short,
        )
        self._bind_call("xlDeactivateChannel", [ctypes.c_long, ctypes.c_uint64], ctypes.c_short)
        self._bind_call(
            "xlCanSetChannelBitrate",
            [ctypes.c_long, ctypes.c_uint64, ctypes.c_uint32],
            ctypes.c_short,
        )
        self._bind_call(
            "xlCanSetChannelMode",
            [ctypes.c_long, ctypes.c_uint64, ctypes.c_int, ctypes.c_int],
            ctypes.c_short,
        )
        self._bind_call(
            "xlReceive",
            [ctypes.c_long, ctypes.POINTER(ctypes.c_uint32), ctypes.POINTER(_XlEvent)],
            ctypes.c_short,
        )
        self._bind_call(
            "xlCanTransmit",
            [
                ctypes.c_long,
                ctypes.c_uint64,
                ctypes.POINTER(ctypes.c_uint32),
                ctypes.POINTER(_XlEvent),
            ],
            ctypes.c_short,
        )
        self._bind_call(
            "xlCanReceive",
            [ctypes.c_long, ctypes.POINTER(_XlCanRxEvent)],
            ctypes.c_short,
        )
        self._bind_call(
            "xlCanTransmitEx",
            [
                ctypes.c_long,
                ctypes.c_uint64,
                ctypes.c_uint32,
                ctypes.POINTER(ctypes.c_uint32),
                ctypes.POINTER(_XlCanTxEvent),
            ],
            ctypes.c_short,
        )
        self._bind_call(
            "xlCanFdSetConfiguration",
            [ctypes.c_long, ctypes.c_uint64, ctypes.POINTER(_XlCanFdConfig)],
            ctypes.c_short,
        )

    def _bind_call(self, name: str, argtypes: list[object], restype: object) -> None:
        function = getattr(self._library, name)
        function.argtypes = argtypes
        function.restype = restype
        setattr(self, name, function)

    def check(self, code: int, action: str) -> None:
        if code == _XL_SUCCESS:
            return
        detail = self._xl_get_error_string(code)
        error = VectorCanError(action, code, detail.decode(errors="replace") if detail else "")
        if code in {_XL_ERR_PORT_IS_OFFLINE, _XL_ERR_INVALID_PORT, _XL_ERR_HW_NOT_PRESENT}:
            raise CanChannelDisconnectedError(
                str(error),
                vendor="vector",
                operation=action,
                vendor_code=code,
            )
        raise error

    def driver_config(self) -> _XlDriverConfig:
        config = _XlDriverConfig()
        self.check(self.xlGetDriverConfig(ctypes.byref(config)), "读取 Vector 通道配置")
        return config


def _find_vector_dll() -> Path:
    is_64_bit = ctypes.sizeof(ctypes.c_void_p) == 8
    name = "vxlapi64.dll" if is_64_bit else "vxlapi.dll"
    configured = os.environ.get("VECTOR_XL_DLL")
    if configured:
        candidate = Path(configured).expanduser().resolve()
        if not candidate.is_file():
            raise FileNotFoundError(f"Vector DLL does not exist: {candidate}")
        return candidate
    return Path(name)
