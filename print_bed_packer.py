"""Backward-compatible import for the implementation in tools."""

import sys
from tools import print_bed_packer as _implementation

sys.modules[__name__] = _implementation
