"""Backward-compatible import for the implementation in tools."""

import sys
from tools import maker_assistant as _implementation

sys.modules[__name__] = _implementation
