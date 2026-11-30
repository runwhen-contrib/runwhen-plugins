from snow_ticket_ops.reads import list_assignment_groups


def main(ctx):
    return {"values": list_assignment_groups(ctx, ctx.settings.max_pages)}
