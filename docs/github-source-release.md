# GitHub source preview

Project source is licensed under MIT, with copyright attributed to Zephyr.
See [LICENSE](../LICENSE). Vendor SDKs have separate terms.

## Release contents

Include Python source, tests, packaging configuration, and documentation.
Exclude the staged `drivers/` subtree and generated local wheels from the
public source repository and release assets. The scope and evidence for each
vendor SDK are in [redistribution.md](redistribution.md).

A public source checkout can be installed with `python -m pip install .`.
The default build contains Python code and accepts a vendor SDK directory at
runtime. The internal Windows bundle uses `CAN_BRIDGE_BUNDLE_SDK=1` and
includes the staged Windows x64 SDKs. Review vendor permissions before making
that artifact available externally.

## Verification

Build the default wheel and source archive with `uv build`. Check the
archives for vendor DLLs, SDK files and local build products. Install the
source wheel into a fresh environment and run the unit tests. Record the
hardware and driver versions separately from the software-only CI results.
