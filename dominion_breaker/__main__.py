"""Entry point for ``python -m dominion_breaker``."""

from __future__ import annotations

import sys

from dominion_breaker.cli import main

if __name__ == "__main__":
    sys.exit(main())
