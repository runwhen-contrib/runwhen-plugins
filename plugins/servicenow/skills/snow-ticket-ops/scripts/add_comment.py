from snow_ticket_ops.writes import add_comment


def main(ctx, id, text):
    return {"objects": add_comment(ctx, id, text)}
