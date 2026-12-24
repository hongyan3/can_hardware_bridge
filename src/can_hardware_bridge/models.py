"""Protocol-neutral CAN channel and frame models."""

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from time import monotonic_ns


class CanDirection(str, Enum):
    RX = "rx"
    TX = "tx"


class CanTimestampSource(str, Enum):
    APPLICATION = "application"
    HOST_OBSERVED = "host_observed"


class CanVendorClock(str, Enum):
    VECTOR_XL = "vector_xl"
    TOSUN_SDK_HOST = "tosun_sdk_host"
    ZLG_SDK = "zlg_sdk"


class CanFrameKind(str, Enum):
    DATA = "data"
    ERROR = "error"


class CanErrorKind(str, Enum):
    ACK = "ack_error"
    CRC = "crc_error"
    STUFF = "stuff_error"
    FORM = "form_error"
    BIT_RECESSIVE = "bit_recessive_error"
    BIT_DOMINANT = "bit_dominant_error"
    OTHER = "other_error"
    BUS = "bus_error"
    UNKNOWN = "unknown_error"


@dataclass(frozen=True, slots=True)
class CanErrorInfo:
    """Vendor-neutral error details attached to an error CAN frame."""

    kinds: tuple[CanErrorKind, ...]
    vendor_code: int | None = None

    def __post_init__(self) -> None:
        if not self.kinds:
            raise ValueError("CAN error frame must have at least one error kind")
        if any(not isinstance(kind, CanErrorKind) for kind in self.kinds):
            raise TypeError("CAN error kinds must use CanErrorKind")

    @property
    def display_key(self) -> str:
        if len(self.kinds) == 1:
            return self.kinds[0].value
        return "|".join(kind.value for kind in self.kinds)


@dataclass(frozen=True, slots=True)
class PhysicalCanChannel:
    physical_id: str
    provider_id: str
    provider_name: str
    display_name: str
    serial_number: str
    channel_index: int
    supports_fd: bool
    # Hardware model is intentionally distinct from the provider name.  One
    # provider can expose many adapter models (for example Vector VN1640A).
    device_model: str = ""


@dataclass(frozen=True, slots=True)
class CanFrame:
    arbitration_id: int
    data: bytes
    physical_channel: str = ""
    direction: CanDirection = CanDirection.TX
    is_extended: bool = False
    is_fd: bool = False
    bitrate_switch: bool = False
    timestamp: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    monotonic_ns: int = field(default_factory=monotonic_ns)
    sequence: int = 0
    error: CanErrorInfo | None = None
    timestamp_source: CanTimestampSource = CanTimestampSource.APPLICATION
    vendor_timestamp_ns: int | None = None
    vendor_clock: CanVendorClock | None = None

    @property
    def kind(self) -> CanFrameKind:
        return CanFrameKind.ERROR if self.error is not None else CanFrameKind.DATA

    @property
    def is_error_frame(self) -> bool:
        return self.error is not None

    @property
    def error_type(self) -> str:
        """Stable serialisation key retained for models and CSV/ASC logs."""
        return self.error.display_key if self.error is not None else ""
