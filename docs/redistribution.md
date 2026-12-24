# Vendor SDK redistribution review

This review applies to the Windows x64 files staged for the local wheel. It does
not grant permissions or cover a different SDK release or kernel driver.

| Backend | Files reviewed | Evidence | Public wheel status |
| --- | --- | --- | --- |
| Vector | Repository copy of `vxlapi64.dll` | The [Vector XL Driver Library page](https://www.vector.com/en/business-unit/testing-validation-diagnostics/products/network-interfaces/xl-driver-library/) identifies the DLL as part of the SDK. The repository copy has no accompanying redistribution agreement. | Pending. Obtain the applicable terms for the exact DLL and retain any required notices. |
| TOSUN | Windows x64 files from `libTSCANAPI 1.4.9` | The installed artifact describes its license as MIT in metadata, while its two supplied license files contain Apache-2.0 text. The [TOSUN SDK download page](https://www.tosunai.com/downloads/tsmaster-api/) documents the SDK. The separate [tscan.lib distribution](https://pypi.org/project/tscan.lib/) declares Apache-2.0, which does not resolve the conflicting records for this artifact. | Pending. Confirm which terms cover every bundled DLL or switch to a verified official distribution and retest. |
| ZLG | `zlgcan.dll` and original `kerneldlls` from the [official CAN library download](https://www.zlg.cn/can/down/down/id/223.html) | The included `zlgcan License.txt` expressly permits binary redistribution under conditions. | Conditional. Preserve the original copyright, conditions and disclaimer in the distributed materials. Observe the restriction on use of names for endorsement. Review any additional notices if the SDK contents change. |

The current wheel is an internal integration artifact. Publish a bundled wheel
after both pending SDK reviews are resolved. Project source is licensed
separately under [MIT](../LICENSE). Record the exact SDK sources and the SHA-256 of the wheel reviewed for
release. Windows hardware drivers supplied as separate vendor installers are
outside this review.


## Native binary identifiers

| DLL | Windows file version | SHA-256 |
| --- | --- | --- |
| `vxlapi64.dll` | 20.30.14.0 | `09803cd44b0d90c7dfb883c4c5a850bebe2367227abb7cbcb4ad647e0e31c212` |
| `libTSCAN.dll` | 1.0.0.45 | `5aeca771c4d2ba8c466f0bc86f35bbf4537ec63a69453cfb5c6d473aeaee881c` |
| `zlgcan.dll` | No file version resource | `ba5d526921a2b5c491bb1105ef045763b10d7d4f3780a9dcb7c111bf03cbc71c` |
