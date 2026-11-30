from snow_ticket_ops.reads import get_incident


def main(ctx, id):
    return {"incident": get_incident(ctx, id)}
