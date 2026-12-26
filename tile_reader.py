"""Backward-compatible import for the implementation in tools."""

import sys
from tools import tile_reader as _implementation

sys.modules[__name__] = _implementation
