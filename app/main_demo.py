"""Temporary demo entry point: `python -m app.main_demo [config.yaml]`.

It runs the same controller as `python -m app`, which polls the heat pump and logs every
poll result. A copy of that code lived here; this wrapper keeps the command working
without a second implementation to keep in step.

**TO BE REMOVED** once Home Assistant integration is implemented.
See docs/roadmap.md for the next iteration.
"""

from __future__ import annotations

import sys

from app.main import main as run_controller


def main(config_path: str = "config.yaml") -> int:
    """Run the controller with the given config file and return its exit code."""
    return run_controller(["--config", config_path])


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:2]))
