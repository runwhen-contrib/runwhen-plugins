from linear_base.fetch import get_issue_event


def main(ctx, id):
    return {"events": get_issue_event(ctx, id)}
