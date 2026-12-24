"""Scan independent CAN backends and route channels by physical identity."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from threading import Lock
from typing import Protocol

from .errors import CanDriverError, CanDriverErrorKind
from .interfaces import CanChannelPort, CanProviderPort
from .models import PhysicalCanChannel
from .providers import open_provider

_DEFAULT_VENDORS = ("vector", "tosun", "zlg")


class CanScanState(str, Enum):
    AVAILABLE = "available"
    EMPTY = "empty"
    PARTIAL = "partial"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class CanScanIssue:
    message: str
    exception_type: str | None = None
    kind: CanDriverErrorKind | None = None
    operation: str | None = None
    vendor_code: int | None = None


@dataclass(frozen=True, slots=True)
class CanProviderScanStatus:
    provider_id: str
    state: CanScanState
    channel_count: int
    issues: tuple[CanScanIssue, ...] = ()


@dataclass(frozen=True, slots=True)
class CanScanResult:
    channels: tuple[PhysicalCanChannel, ...] = ()
    provider_statuses: tuple[CanProviderScanStatus, ...] = ()


class CanDiscoveryPort(Protocol):
    @property
    def provider_id(self) -> str: ...

    def discover_channels(self) -> Sequence[PhysicalCanChannel]: ...


def scan_providers(providers: Sequence[CanDiscoveryPort]) -> CanScanResult:
    """Scan providers in order, retaining usable channels from every successful SDK."""
    statuses = []
    channels: dict[str, PhysicalCanChannel] = {}
    for provider in providers:
        issues = []
        found = 0
        try:
            discovered = tuple(provider.discover_channels())
        except Exception as exc:
            error = exc if isinstance(exc, CanDriverError) else None
            statuses.append(
                CanProviderScanStatus(
                    provider.provider_id,
                    CanScanState.FAILED,
                    0,
                    (
                        CanScanIssue(
                            str(exc),
                            type(exc).__name__,
                            error.kind if error else None,
                            error.operation if error else None,
                            error.vendor_code if error else None,
                        ),
                    ),
                )
            )
            continue
        for channel in discovered:
            if channel.provider_id != provider.provider_id or not channel.physical_id.strip():
                issues.append(CanScanIssue(f"Invalid channel identity: {channel.physical_id!r}"))
                continue
            if channel.physical_id in channels:
                issues.append(CanScanIssue(f"Duplicate physical channel ID: {channel.physical_id}"))
                continue
            channels[channel.physical_id] = channel
            found += 1
        if issues:
            state = CanScanState.PARTIAL if found else CanScanState.FAILED
        else:
            state = CanScanState.AVAILABLE if found else CanScanState.EMPTY
        statuses.append(CanProviderScanStatus(provider.provider_id, state, found, tuple(issues)))
    ordered = sorted(
        channels.values(),
        key=lambda item: (
            item.provider_name.casefold(),
            item.serial_number,
            item.channel_index,
            item.physical_id,
        ),
    )
    return CanScanResult(tuple(ordered), tuple(statuses))


class CanManager:
    """Own persistent backend instances and the last completed discovery catalog."""

    def __init__(
        self,
        providers: Sequence[CanProviderPort] | None = None,
        *,
        sdk_paths: Mapping[str, str | Path] | None = None,
        application_name: str = "can_hardware_bridge",
    ) -> None:
        if providers is not None and sdk_paths is not None:
            raise ValueError("sdk_paths applies to the built-in CAN providers")
        if providers is None:
            paths = sdk_paths or {}
            if unknown := paths.keys() - set(_DEFAULT_VENDORS):
                raise ValueError(f"Unknown CAN vendors in sdk_paths: {', '.join(sorted(unknown))}")
            providers = tuple(
                open_provider(vendor, sdk_path=paths.get(vendor), application_name=application_name)
                for vendor in _DEFAULT_VENDORS
            )
        self._providers: dict[str, CanProviderPort] = {}
        for provider in providers:
            key = provider.provider_id
            if not key.strip() or key != key.strip() or key in self._providers:
                raise ValueError(f"Invalid or duplicate CAN provider ID: {key!r}")
            self._providers[key] = provider
        self._lock = Lock()
        self._channels: dict[str, PhysicalCanChannel] | None = None

    def scan(self) -> CanScanResult:
        """Refresh the catalog without opening logical channels or setting bitrates."""
        with self._lock:
            return self._scan_locked()

    def _scan_locked(self) -> CanScanResult:
        result = scan_providers(tuple(self._providers.values()))
        self._channels = {channel.physical_id: channel for channel in result.channels}
        return result

    def open_channel(
        self,
        channel: PhysicalCanChannel | str,
        *,
        bitrate_kbps: int,
        data_bitrate_kbps: int = 2000,
        fd_enabled: bool = False,
    ) -> CanChannelPort:
        """Open a physical channel using the current catalog, scanning lazily if needed."""
        physical_id = channel if isinstance(channel, str) else channel.physical_id
        with self._lock:
            if self._channels is None:
                self._scan_locked()
            assert self._channels is not None
            current = self._channels.get(physical_id)
            if current is None or (
                isinstance(channel, PhysicalCanChannel)
                and current.provider_id != channel.provider_id
            ):
                raise ValueError(f"CAN physical channel not found: {physical_id}")
            provider = self._providers[current.provider_id]
            port = provider.create_channel(
                physical_id=physical_id,
                bitrate_kbps=bitrate_kbps,
                data_bitrate_kbps=data_bitrate_kbps,
                fd_enabled=fd_enabled,
            )
            port.open()
            return port
