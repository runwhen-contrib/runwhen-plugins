from snow_ticket_ops.writes import add_work_note


def main(ctx, id, text):
    return {"objects": add_work_note(ctx, id, text)}
