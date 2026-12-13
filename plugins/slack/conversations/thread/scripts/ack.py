from slack_api import ack


def main(ctx, subject, state, operation_id, message_id, name="eyes"):
    return ack(ctx, subject, state, operation_id, message_id, name)
