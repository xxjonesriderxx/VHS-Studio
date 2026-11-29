"""Shared locations and launch commands for source, portable and frozen runs."""
from pathlib import Path
import sys


def resource_root():
    return Path(sys._MEIPASS) if getattr(sys,'frozen',False) else Path(__file__).resolve().parents[2]


def entry_command():
    return [sys.executable] if getattr(sys,'frozen',False) else [sys.executable,str(resource_root()/'app.py')]


def configure_source_runtime():
    """Reuse optional local development dependencies from one entry point."""
    if getattr(sys,'frozen',False) or sys.flags.no_site:return
    import site
    root=resource_root()
    site.addsitedir(str(root/'builddeps'))
    vendor=str(root/'vendor')
    if (root/'vendor').is_dir() and vendor not in sys.path:sys.path.insert(0,vendor)
