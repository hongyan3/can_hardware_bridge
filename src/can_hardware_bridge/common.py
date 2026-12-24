"""Shared conversion rules for concrete CAN hardware adapters."""

from datetime import datetime
from functools import wraps

from .models import (
    CanDirection,
    CanErrorInfo,
    CanErrorKind,
    CanFrame,
    CanTimestampSource,
    CanVendorClock,
)

CAN_FD_DLC_LENGTHS = (0, 1, 2, 3, 4, 5, 6, 7, 8, 12, 16, 20, 24, 32, 48, 64)


def serialized_io(method):
    """Serialize channel lifecycle and I/O without any application worker."""

    @wraps(method)
    def invoke(self, *args, **kwargs):
        with self._io_lock:
            return method(self, *args, **kwargs)

    return invoke


def can_dlc_to_length(dlc: int) -> int:
    if not 0 <= dlc < len(CAN_FD_DLC_LENGTHS):
        raise ValueError(f"无效 CAN DLC：{dlc}")
    return CAN_FD_DLC_LENGTHS[dlc]


def can_length_to_dlc(length: int) -> int:
    if length < 0:
        raise ValueError("CAN 数据长度不能为负数")
    for dlc, capacity in enumerate(CAN_FD_DLC_LENGTHS):
        if length <= capacity:
            return dlc
    raise ValueError("CAN FD 数据长度不能超过 64 字节")


def validate_can_identifier(identifier: int, is_extended: bool) -> None:
    maximum = 0x1FFFFFFF if is_extended else 0x7FF
    if not 0 <= identifier <= maximum:
        raise ValueError("CAN ID 超出标准帧或扩展帧范围")


def make_error_frame(
    *,
    physical_channel: str,
    direction: CanDirection,
    error_kinds: tuple[CanErrorKind, ...],
    timestamp: datetime,
    monotonic_ns: int,
    sequence: int,
    vendor_code: int | None = None,
    vendor_timestamp_ns: int | None = None,
    vendor_clock: CanVendorClock | None = None,
) -> CanFrame:
    """Build the single error-frame representation shared by every vendor."""
    return CanFrame(
        physical_channel=physical_channel,
        arbitration_id=0,
        data=b"",
        direction=direction,
        is_extended=False,
        is_fd=False,
        bitrate_switch=False,
        timestamp=timestamp,
        monotonic_ns=monotonic_ns,
        sequence=sequence,
        error=CanErrorInfo(error_kinds, vendor_code),
        timestamp_source=CanTimestampSource.HOST_OBSERVED,
        vendor_timestamp_ns=vendor_timestamp_ns,
        vendor_clock=vendor_clock,
    )
