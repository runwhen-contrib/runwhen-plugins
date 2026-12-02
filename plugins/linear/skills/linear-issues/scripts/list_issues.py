from linear_base.search import list_issues


def main(ctx, team=None, state=None, assignee=None, updated_since=None, limit=20):
    return {"issues": list_issues(ctx, team, state, assignee, updated_since, limit)}
