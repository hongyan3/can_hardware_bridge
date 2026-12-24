"""Windows DLL bindings for the TOSUN CAN SDK."""

from __future__ import annotations

import atexit
import ctypes as c
import importlib.util
import os
import sys
from pathlib import Path
from threading import Lock
from types import ModuleType, SimpleNamespace

from ..errors import CanDriverError, CanDriverErrorKind

_RX_TX_FLAG = 0x01
_REMOTE_FLAG = 0x02
_EXTENDED_FLAG = 0x04
_FD_FLAG = 0x01
_BITRATE_SWITCH_FLAG = 0x02

_sdk_lock = Lock()
_loaded_sdk: tuple[Path, ModuleType] | None = None


class _CanFdFrame(c.Structure):
    _pack_ = 1
    _fields_ = [
        ("FIdxChn", c.c_uint8),
        ("FProperties", c.c_uint8),
        ("FDLC", c.c_uint8),
        ("FFDProperties", c.c_uint8),
        ("FIdentifier", c.c_int32),
        ("FTimeUs", c.c_uint64),
        ("FData", c.c_uint8 * 64),
    ]


def _find_dll(sdk_directory: Path | None) -> Path:
    architecture = "x64" if c.sizeof(c.c_void_p) == 8 else "x86"
    if configured := os.environ.get("TOSUN_TSCAN_DLL"):
        path = Path(configured).expanduser().resolve()
        if not path.is_file():
            raise FileNotFoundError(f"TOSUN DLL 不存在：{path}")
        return path
    candidates = []
    if sdk_directory is not None:
        candidates.append(sdk_directory / architecture / "libTSCAN.dll")
        candidates.append(sdk_directory / "libTSCAN.dll")
    # Existing development installations can provide the vendor binaries.
    # Looking up the package location does not execute the Python wrapper.
    spec = importlib.util.find_spec("libTSCANAPI")
    if spec and spec.submodule_search_locations:
        for location in spec.submodule_search_locations:
            candidates.append(Path(location) / "windows" / architecture / "libTSCAN.dll")
    for candidate in candidates:
        if candidate.is_file():
            return candidate.resolve()
    raise FileNotFoundError(
        f"未找到 TOSUN {architecture} libTSCAN.dll。请设置 TOSUN_TSCAN_DLL 为 DLL 完整路径。"
    )


def _load_sdk(sdk_directory: Path | None = None) -> ModuleType:
    """Initialize one native SDK per process without importing libTSCANAPI."""
    global _loaded_sdk
    if sys.platform != "win32":
        raise CanDriverError(
            "TOSUN CAN 需要 Windows SDK",
            kind=CanDriverErrorKind.SDK_LOAD,
            vendor="tosun",
            operation="load_sdk",
        )
    with _sdk_lock:
        try:
            path = _find_dll(sdk_directory)
        except OSError as exc:
            raise CanDriverError(
                str(exc),
                kind=CanDriverErrorKind.SDK_LOAD,
                vendor="tosun",
                operation="load_sdk",
                vendor_code=getattr(exc, "winerror", None),
            ) from exc
        if _loaded_sdk is not None:
            active_path, sdk = _loaded_sdk
            if active_path != path:
                raise CanDriverError(
                    f"TOSUN SDK 已加载：{active_path}，切换 DLL 需要重启",
                    kind=CanDriverErrorKind.BUSY,
                    vendor="tosun",
                    operation="load_sdk",
                )
            return sdk
        dll_directory = None
        try:
            dll_directory = os.add_dll_directory(str(path.parent))
            library = c.WinDLL(str(path))
            sdk = _bind(library)
            library.initialize_lib_tscan(True, True, False)
        except (OSError, AttributeError) as exc:
            if dll_directory is not None:
                dll_directory.close()
            raise CanDriverError(
                f"加载 TOSUN DLL 失败：{path}（{exc}）",
                kind=CanDriverErrorKind.SDK_LOAD,
                vendor="tosun",
                operation="load_sdk",
                vendor_code=getattr(exc, "winerror", None),
            ) from exc
        atexit.register(dll_directory.close)
        atexit.register(library.finalize_lib_tscan)
        _loaded_sdk = path, sdk
        return sdk


def _bind(library) -> ModuleType:
    status = c.c_int32
    handle = c.c_size_t
    count_ref = c.POINTER(c.c_int32)
    string_ref = c.POINTER(c.c_char_p)
    frame_ref = c.POINTER(_CanFdFrame)
    signatures = {
        "initialize_lib_tscan": (None, c.c_bool, c.c_bool, c.c_bool),
        "finalize_lib_tscan": (None,),
        "tscan_scan_devices": (status, count_ref),
        "tscan_get_device_info": (status, handle, string_ref, string_ref, string_ref),
        "tscan_get_can_channel_count": (status, handle, count_ref, c.POINTER(c.c_bool)),
        "tscan_get_error_description": (status, status, string_ref),
        "tscan_connect": (status, c.c_char_p, c.POINTER(handle)),
        "tscan_disconnect_by_handle": (status, handle),
        "tscan_config_canfd_by_baudrate": (
            status,
            handle,
            status,
            c.c_double,
            c.c_double,
            status,
            status,
            c.c_bool,
        ),
        "tsfifo_clear_canfd_receive_buffers": (status, handle, status),
        "tsfifo_receive_canfd_msgs": (
            status,
            handle,
            frame_ref,
            count_ref,
            status,
            status,
        ),
        "tscan_transmit_canfd_async": (status, handle, frame_ref),
    }
    sdk = ModuleType("tosun_native_sdk")
    for name, (result, *arguments) in signatures.items():
        function = getattr(library, name)
        function.restype = result
        function.argtypes = arguments
        setattr(sdk, name, function)
    sdk.tsapp_connect = sdk.tscan_connect
    sdk.tsapp_disconnect_by_handle = sdk.tscan_disconnect_by_handle
    sdk.tsapp_configure_baudrate_canfd = sdk.tscan_config_canfd_by_baudrate
    sdk.tsapp_transmit_canfd_async = sdk.tscan_transmit_canfd_async
    sdk.s32 = c.c_int32
    sdk.TLIBCANFD = _CanFdFrame
    sdk.READ_TX_RX_DEF = SimpleNamespace(TX_RX_MESSAGES=1)
    return sdk


def _error_text(sdk: ModuleType, code: int) -> str:
    description = c.c_char_p()
    try:
        sdk.tscan_get_error_description(code, description)
    except Exception:
        return f"错误码 {code}"
    return description.value.decode(errors="replace") if description.value else f"错误码 {code}"
