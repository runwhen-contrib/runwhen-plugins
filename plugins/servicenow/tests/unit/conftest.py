"""Import paths for the servicenow tests: every item's own lib packages (D162: skills, connector,
events each carry a copy) and the fixture instance."""

import sys
from pathlib import Path

PLUGIN = Path(__file__).parents[2]
# Insert the skill last so skill tests exercise its implementation rather than an
# event-owned library copy with the same legacy package name.
for path in (
    *sorted(PLUGIN.glob("events/*/lib")),
    *sorted(PLUGIN.glob("connectors/*/lib")),
    *sorted(PLUGIN.glob("skills/*/lib")),
    PLUGIN / "tests" / "fixtures" / "instance",
):
    sys.path.insert(0, str(path))
