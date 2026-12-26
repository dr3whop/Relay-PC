"""Backward-compatible import for the implementation in tools."""

if __name__ == "__main__":
    from runpy import run_module

    run_module("tools.slicer_inspector", run_name="__main__")
else:
    import sys
    from tools import slicer_inspector as _implementation

    sys.modules[__name__] = _implementation
