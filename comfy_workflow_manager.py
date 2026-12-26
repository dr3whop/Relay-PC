"""Backward-compatible import for the implementation in tools."""

import sys
from tools import comfy_workflow_manager as _implementation

sys.modules[__name__] = _implementation
