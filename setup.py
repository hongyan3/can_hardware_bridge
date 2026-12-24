"""Build a source-only wheel by default. Native bundles are internal artifacts."""

import os
import platform
import sys
from pathlib import Path

from setuptools import setup
from setuptools.command.bdist_wheel import bdist_wheel

BUNDLE_SDK = os.environ.get("CAN_BRIDGE_BUNDLE_SDK") == "1"


class WindowsSdkWheel(bdist_wheel):
    def finalize_options(self):
        super().finalize_options()
        self.root_is_pure = False

    def get_tag(self):
        return "py3", "none", "win_amd64"

    def run(self):
        if (
            sys.platform != "win32"
            or sys.maxsize <= 2**32
            or platform.machine().casefold() not in {"amd64", "x86_64"}
        ):
            raise RuntimeError("Build this wheel with Windows x64 Python")
        sdk = Path(__file__).parent / "src" / "can_hardware_bridge" / "drivers"
        required = (
            sdk / "vector" / "vxlapi64.dll",
            sdk / "tosun" / "libTSCAN.dll",
            sdk / "zlg" / "zlgcan.dll",
            sdk / "zlg" / "zlgcan License.txt",
        )
        missing = [str(path) for path in required if not path.is_file()]
        if not any((sdk / "zlg" / "kerneldlls").glob("*.dll")):
            missing.append(str(sdk / "zlg" / "kerneldlls"))
        if missing:
            raise RuntimeError("Incomplete SDK bundle: " + ", ".join(missing))
        super().run()


setup(
    cmdclass={"bdist_wheel": WindowsSdkWheel} if BUNDLE_SDK else {},
    package_data={"can_hardware_bridge": ["drivers/**/*"]} if BUNDLE_SDK else {},
    options={"build": {"build_base": "build/bundled" if BUNDLE_SDK else "build/source"}},
)
