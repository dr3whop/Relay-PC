"""Backward-compatible import for the implementation in tools."""

import sys
from tools import prompt_ab_tester as _implementation

sys.modules[__name__] = _implementation
