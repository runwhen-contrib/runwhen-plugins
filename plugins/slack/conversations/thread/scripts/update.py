from slack_api import update_thread


def main(ctx, subject, state, message, operation_id):
    return update_thread(ctx, subject, state, message, operation_id)
