from slack_api import post_thread


def main(ctx, subject, state, message, operation_id, operation_started_at, in_reply_to=None):
    return post_thread(ctx, subject, state, message, operation_id, operation_started_at)
