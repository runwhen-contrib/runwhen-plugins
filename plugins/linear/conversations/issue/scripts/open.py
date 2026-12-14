from linear_conversation import open_conversation


def main(ctx, target, message, operation_id, operation_started_at):
    return open_conversation(ctx, target, message, operation_id)
