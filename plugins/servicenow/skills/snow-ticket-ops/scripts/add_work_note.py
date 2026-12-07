from snow_ticket_ops.writes import add_work_note


def main(ctx, id, text, operation_id=""):
    return {"objects": add_work_note(ctx, id, text, operation_id)}
