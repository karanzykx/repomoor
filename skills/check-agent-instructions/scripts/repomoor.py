#!/usr/bin/env python3
"""Bundled copy of RepoMoor, made by scripts/sync-skill.py. Edit src/repomoor instead."""
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from repomoor.cli import main
    raise SystemExit(main())
