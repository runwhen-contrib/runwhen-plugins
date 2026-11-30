from snow_ticket_ops.writes import resolve_incident


def main(ctx, id, close_code, close_notes):
    return {"objects": resolve_incident(ctx, id, close_code, close_notes)}
