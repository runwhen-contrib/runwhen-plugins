from snow_ticket_ops.reads import get_incident_event


def main(ctx, id, principal=""):
    return {"events": get_incident_event(ctx, id, principal)}
