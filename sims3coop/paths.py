"""Separate read-only application resources from durable player data."""
import os
from pathlib import Path
import sys

FROZEN = bool(getattr(sys, "frozen", False))
RESOURCES = Path(__file__).resolve().parents[1]
WORKSPACE = (Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
             / "Sims3Coop") if FROZEN else RESOURCES


def worker_command(args):
    prefix = ["--worker"] if FROZEN else ["-m", "sims3coop"]
    return [sys.executable, *prefix, *args]
