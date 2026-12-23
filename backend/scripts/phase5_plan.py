"""Print only the planned budgets. This entry point cannot send model requests."""

import json
import sys
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from phase5.plan import manifest

    print(json.dumps(manifest(), indent=2))
