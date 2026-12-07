import pathlib
import sys

lib = str(pathlib.Path(__file__).resolve().parents[1] / "lib")
if lib not in sys.path:
    sys.path.append(lib)

from snow_journal import poll


def main(ctx, cursor="", filter=None):
    events, next_cursor = poll(
        ctx,
        cursor,
        max_pages=ctx.settings.max_pages,
        page_size=ctx.settings.page_size,
        overlap_seconds=ctx.settings.overlap_seconds,
        bot_user_id=ctx.settings.bot_user_id,
        addressed_marker=ctx.settings.addressed_marker,
        instance=ctx.settings.instance,
    )
    return {"events": events, "nextCursor": next_cursor}
