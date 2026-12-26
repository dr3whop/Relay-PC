"""Backward-compatible import for the implementation in tools."""

if __name__ == "__main__":
    from runpy import run_module

    run_module("tools.tile_capture", run_name="__main__")
else:
    import sys
    from tools import tile_capture as _implementation

    sys.modules[__name__] = _implementation
