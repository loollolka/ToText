"""Entry point: opens the ToText window. Files can be given as arguments."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from vtekst.app import main  # noqa: E402 - the path comes first, then the import

sys.exit(main())
