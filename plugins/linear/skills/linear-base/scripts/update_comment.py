from linear_base.writes import update_comment


def main(ctx, comment_id, body):
    return {"objects": update_comment(ctx, comment_id, body)}
