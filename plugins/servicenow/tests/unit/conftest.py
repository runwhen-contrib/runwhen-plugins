"""Import paths for the servicenow tests: the skills' lib packages and the fixture instance."""

import sys
from pathlib import Path

PLUGIN = Path(__file__).parents[2]
for path in (
    PLUGIN / "skills" / "snow-ticket-ops" / "lib",
    PLUGIN / "skills" / "snow-base" / "lib",
    PLUGIN / "tests" / "fixtures" / "instance",
):
    sys.path.insert(0, str(path))
