"""Entry point for `python -m rtl_prove`."""

import sys

from .cli import main

if __name__ == "__main__":
    sys.exit(main())
