"""Reusable CAN transports; importing this package never loads a vendor SDK."""

from .errors import CanChannelBusyError, CanDriverError, CanDriverErrorKind
from .interfaces import CanChannelDisconnectedError, CanChannelPort, CanProviderPort
from .manager import (
    CanDiscoveryPort,
    CanManager,
    CanProviderScanStatus,
    CanScanIssue,
    CanScanResult,
    CanScanState,
    scan_providers,
)
from .models import (
    CanDirection,
    CanErrorInfo,
    CanErrorKind,
    CanFrame,
    CanTimestampSource,
    CanVendorClock,
    PhysicalCanChannel,
)
from .providers import bundled_sdk_root, open_provider
from .tosun import TosunCanProvider
from .vector import VectorCanProvider
from .zlg import ZlgCanProvider

__all__ = [
    "CanChannelDisconnectedError",
    "CanChannelBusyError",
    "CanDriverError",
    "CanDriverErrorKind",
    "CanTimestampSource",
    "CanVendorClock",
    "CanManager",
    "CanScanResult",
    "CanScanState",
    "CanScanIssue",
    "CanProviderScanStatus",
    "CanDiscoveryPort",
    "scan_providers",
    "CanChannelPort",
    "CanProviderPort",
    "CanDirection",
    "CanErrorInfo",
    "CanErrorKind",
    "CanFrame",
    "PhysicalCanChannel",
    "TosunCanProvider",
    "VectorCanProvider",
    "ZlgCanProvider",
    "open_provider",
    "bundled_sdk_root",
]
