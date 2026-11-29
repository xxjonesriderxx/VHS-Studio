"""Compatibility entry point for a source checkout and the portable launcher."""
from pathlib import Path
import sys

if not getattr(sys,'frozen',False):
    sys.path.insert(0,str(Path(__file__).resolve().parent/'src'))

from vhs_studio.app import main

if __name__=='__main__':
    main()
