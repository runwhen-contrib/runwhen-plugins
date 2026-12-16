from slack_webhook import send_webhook


def main(ctx, target, message, operation_id, operation_started_at):
    return send_webhook(ctx, target, message, operation_id, operation_started_at)
