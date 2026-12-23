"""Windows interactive entry. Only after operator approval."""

import sys
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from connect import main

    sys.exit(main())
