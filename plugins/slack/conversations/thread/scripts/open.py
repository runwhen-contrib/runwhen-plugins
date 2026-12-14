from slack_api import open_thread


def main(ctx, target, message, operation_id, operation_started_at):
    return open_thread(ctx, target, message, operation_id, operation_started_at)
