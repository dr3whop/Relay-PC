"""Backward-compatible import for the implementation in tools."""

import sys
from tools import live_game_control as _implementation

sys.modules[__name__] = _implementation
