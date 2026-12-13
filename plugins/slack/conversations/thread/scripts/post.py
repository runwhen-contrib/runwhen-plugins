from slack_api import post_thread


def main(ctx, subject, state, message, operation_id):
    return post_thread(ctx, subject, state, message, operation_id)
