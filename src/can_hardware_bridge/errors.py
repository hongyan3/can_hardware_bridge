"""Public error categories for native CAN backends."""

from enum import Enum


class CanDriverErrorKind(str, Enum):
    SDK_LOAD = "sdk_load"
    CHANNEL_CLOSED = "channel_closed"
    DISCONNECTED = "disconnected"
    BUS_OFF = "bus_off"
    BUSY = "busy"
    TX_REJECTED = "tx_rejected"
    OPERATION_FAILED = "operation_failed"


class CanDriverError(RuntimeError):
    """A failed native operation with the original vendor status, if supplied."""

    def __init__(
        self,
        message: str,
        *,
        kind: CanDriverErrorKind = CanDriverErrorKind.OPERATION_FAILED,
        vendor: str | None = None,
        operation: str | None = None,
        vendor_code: int | None = None,
    ) -> None:
        super().__init__(message)
        self.kind = kind
        self.vendor = vendor
        self.operation = operation
        self.vendor_code = vendor_code


class CanChannelBusyError(CanDriverError, ConnectionError):
    """The requested device or channel has already been claimed."""

    def __init__(self, message, *, vendor=None, operation=None, vendor_code=None):
        super().__init__(
            message,
            kind=CanDriverErrorKind.BUSY,
            vendor=vendor,
            operation=operation,
            vendor_code=vendor_code,
        )


class CanChannelDisconnectedError(CanDriverError, ConnectionError):
    """The channel handle is unavailable or the controller is bus-off."""

    def __init__(
        self,
        message: str,
        *,
        kind: CanDriverErrorKind = CanDriverErrorKind.DISCONNECTED,
        vendor: str | None = None,
        operation: str | None = None,
        vendor_code: int | None = None,
    ) -> None:
        super().__init__(
            message,
            kind=kind,
            vendor=vendor,
            operation=operation,
            vendor_code=vendor_code,
        )
