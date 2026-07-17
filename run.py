#!/usr/bin/env python3
"""Run bale-message-sender without installing it: python run.py --help"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "src"))

from bale_message_sender.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
