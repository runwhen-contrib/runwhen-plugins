from linear_base.search import search_issues


def main(ctx, query, team=None, limit=20):
    return {"issues": search_issues(ctx, query, team, limit)}
