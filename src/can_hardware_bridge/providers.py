"""Resolve bundled SDK paths and create native CAN providers."""

from pathlib import Path

from .interfaces import CanProviderPort
from .tosun import TosunCanProvider
from .vector import VectorCanProvider
from .zlg import ZlgCanProvider

_DRIVERS = Path(__file__).resolve().parent / "drivers"


def bundled_sdk_root() -> Path:
    """Return the resource directory used by the bundled DLL loaders."""
    return _DRIVERS


def open_provider(
    vendor: str,
    *,
    sdk_path: str | Path | None = None,
    application_name: str = "can_hardware_bridge",
) -> CanProviderPort:
    """Create a lazy-loading backend. sdk_path is the vendor SDK directory."""
    key = vendor.strip().lower()
    if key not in {"vector", "tosun", "zlg"}:
        raise ValueError(f"Unknown CAN vendor: {vendor!r}; use vector, tosun, or zlg")
    directory = Path(sdk_path).expanduser().resolve() if sdk_path is not None else _DRIVERS / key
    if key == "vector":
        return VectorCanProvider(
            dll_path=directory / "vxlapi64.dll", application_name=application_name
        )
    if key == "tosun":
        return TosunCanProvider(sdk_directory=directory)
    return ZlgCanProvider(directory)
