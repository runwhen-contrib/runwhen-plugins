from snow_ticket_ops.search import search_knowledge


def main(ctx, keywords, limit=5):
    return {"articles": search_knowledge(ctx, keywords, limit)}
