from linear_base.fetch import poll_issues


def main(ctx, cursor=""):
    events, next_cursor = poll_issues(ctx, cursor, ctx.settings.max_pages)
    return {"events": events, "nextCursor": next_cursor}
