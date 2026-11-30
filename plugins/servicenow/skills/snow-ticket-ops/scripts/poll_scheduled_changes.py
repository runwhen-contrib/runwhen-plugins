from snow_ticket_ops.polls import poll_scheduled_changes


def main(ctx, cursor="", principal=""):
    events, next_cursor = poll_scheduled_changes(ctx, cursor, ctx.settings.max_pages, principal)
    return {"events": events, "nextCursor": next_cursor}
