import subprocess
import sys
import unittest
from pathlib import Path

from can_hardware_bridge import open_provider


class ProviderTests(unittest.TestCase):
    def test_import_does_not_load_vendor_sdk(self):
        subprocess.run(
            [
                sys.executable,
                "-c",
                "import sys; import can_hardware_bridge; assert 'libTSCANAPI' not in sys.modules",
            ],
            check=True,
        )

    def test_three_providers_can_be_constructed_without_hardware(self):
        for vendor in ("vector", "tosun", "zlg"):
            with self.subTest(vendor=vendor):
                self.assertEqual(open_provider(vendor).provider_id, vendor)

    def test_unknown_provider_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "Unknown CAN vendor"):
            open_provider("other")

    def test_custom_sdk_directory_is_used(self):
        root = Path("custom-sdk").resolve()
        self.assertEqual(open_provider("zlg", sdk_path=root)._directory, root)
