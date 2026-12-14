from slack_api import open_webhook


def main(ctx, target, message, operation_id, operation_started_at):
    return open_webhook(ctx, target, message, operation_id, operation_started_at)
