from slack_api import open_thread


def main(ctx, target, message, operation_id):
    return open_thread(ctx, target, message, operation_id)
