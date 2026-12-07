import sys
from pathlib import Path

# At run time a skill's lib/ is on sys.path (CAP-12); its package is named after the skill.
for lib in sorted((Path(__file__).parents[2] / "skills").glob("*/lib")):
    sys.path.insert(0, str(lib))

# The discovery unit owns its library; the legacy skill copy must not shadow regressions.
sys.path.insert(0, str(Path(__file__).parents[2] / "discovery" / "kubernetes" / "lib"))
