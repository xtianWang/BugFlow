"""Run the offline retrieval benchmark from the checkout."""

import json
import sys
import os
import secrets
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
if __name__ == "__main__":
    os.environ.setdefault("BUGFLOW_SECRET_KEY", secrets.token_hex(32))
    from evaluation.retrieval_eval import run

    print(json.dumps(run(), indent=2))
