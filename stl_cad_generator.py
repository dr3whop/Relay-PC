"""Backward-compatible import for the implementation in tools."""

import sys
from tools import stl_cad_generator as _implementation

sys.modules[__name__] = _implementation
