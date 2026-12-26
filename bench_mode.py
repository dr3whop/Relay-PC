"""Backward-compatible import for the implementation in tools."""

import sys
from tools import bench_mode as _implementation

sys.modules[__name__] = _implementation
