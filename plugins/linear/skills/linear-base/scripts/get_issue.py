from linear_base.fetch import get_issue


def main(ctx, id):
    return {"issue": get_issue(ctx, id)}
