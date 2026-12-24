"""Standard-library-only CAN transport contracts."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol

from .errors import CanChannelDisconnectedError as CanChannelDisconnectedError
from .models import CanFrame, PhysicalCanChannel


class CanChannelPort(Protocol):
    physical_id: str
    reports_tx_echo: bool

    def __enter__(self) -> CanChannelPort: ...
    def __exit__(self, exc_type, exc_value, traceback) -> bool: ...
    def open(self) -> None: ...
    def close(self) -> None: ...
    def receive_batch(self) -> Sequence[CanFrame]: ...
    def send(self, frame: CanFrame) -> None: ...


class CanProviderPort(Protocol):
    provider_id: str
    display_name: str

    def discover_channels(self) -> Sequence[PhysicalCanChannel]: ...
    def create_channel(
        self,
        *,
        physical_id: str,
        bitrate_kbps: int,
        data_bitrate_kbps: int,
        fd_enabled: bool,
    ) -> CanChannelPort: ...


class ChannelLifecycle:
    """Close the owned channel even when the user's body raises."""

    def __enter__(self):
        self.open()
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        self.close()
        return False
