import sys
from pathlib import Path

PLUGIN = Path(__file__).resolve().parents[2]
for lib in [PLUGIN / "connectors/mysql/lib", *sorted((PLUGIN / "skills").glob("*/lib"))]:
    if str(lib) not in sys.path:
        sys.path.insert(0, str(lib))
