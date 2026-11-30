from linear_base.fetch import list_teams


def main(ctx):
    return {"values": list_teams(ctx, ctx.settings.max_pages)}
