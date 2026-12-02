#!/usr/bin/env python3
"""Convenient no-install entry point: `python launcher.py launch gaming`."""

from __future__ import annotations

import sys
from pathlib import Path

# Avoid generating __pycache__/.pyc files on disk during one-click runs
sys.dont_write_bytecode = True

SRC_DIR = Path(__file__).resolve().parent / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from workspace_launcher.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
