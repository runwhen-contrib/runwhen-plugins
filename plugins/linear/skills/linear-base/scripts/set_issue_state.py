from linear_base.writes import set_issue_state


def main(ctx, issue_id, state):
    return {"objects": set_issue_state(ctx, issue_id, state)}
