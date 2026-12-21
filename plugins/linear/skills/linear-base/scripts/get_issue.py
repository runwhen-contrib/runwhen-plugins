from linear_base.errors import RwError
from linear_base.fetch import get_issue


def main(ctx, id=None, identifier=None):
    # Agents reading "OPS-7" in an event tend to pass it as identifier (Linear's own name for it), so both are taken.
    value = (id or "").strip() or (identifier or "").strip()
    if not value:
        raise RwError("invalid_input", "give id (the issue's uuid, or its identifier such as ENG-123) or identifier")
    return {"issue": get_issue(ctx, value)}
