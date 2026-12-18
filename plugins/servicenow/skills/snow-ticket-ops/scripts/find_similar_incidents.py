from snow_ticket_ops.search import find_similar_incidents


def main(ctx, keywords="", ci="", incident="", days=365, limit=10):
    return {"incidents": find_similar_incidents(ctx, keywords, ci, incident, days, limit)}
