from snow_ticket_ops.polls import poll_sla_warnings


def main(ctx, cursor="", principal=""):
    settings = ctx.settings
    events, next_cursor = poll_sla_warnings(
        ctx, cursor, settings.max_pages, settings.sla_warning_percent, principal
    )
    return {"events": events, "nextCursor": next_cursor}
