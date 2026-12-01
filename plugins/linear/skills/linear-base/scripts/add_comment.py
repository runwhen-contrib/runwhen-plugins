from linear_base.writes import add_comment


def main(ctx, issue_id, body):
    return {"objects": add_comment(ctx, issue_id, body)}
