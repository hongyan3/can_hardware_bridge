"""Validate the exact local Windows wheel before integration."""

from __future__ import annotations

import argparse
import hashlib
from pathlib import Path
from zipfile import ZipFile


def verify_wheel(path: Path) -> str:
    with ZipFile(path) as wheel:
        files = wheel.namelist()
        metadata = next(name for name in files if name.endswith(".dist-info/WHEEL"))
        assert "Tag: py3-none-win_amd64" in wheel.read(metadata).decode()
        required = (
            "drivers/vector/vxlapi64.dll",
            "drivers/tosun/libTSCAN.dll",
            "drivers/zlg/zlgcan.dll",
            "drivers/zlg/kerneldlls/devices_property/usbcanfd-400u.xml",
            "drivers/zlg/zlgcan License.txt",
        )
        for relative in required:
            assert any(
                name.endswith(f"can_hardware_bridge/{relative}") for name in files
            ), f"Missing wheel resource: {relative}"
        assert not any("libTSCANAPI/" in name for name in files)
        corrupt = wheel.testzip()
        assert corrupt is None, f"Corrupted wheel entry: {corrupt}"
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("wheel", type=Path)
    args = parser.parse_args()
    print(f"{verify_wheel(args.wheel)}  {args.wheel.name}")


if __name__ == "__main__":
    main()
