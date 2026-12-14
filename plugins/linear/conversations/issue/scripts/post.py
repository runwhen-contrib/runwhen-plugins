from linear_conversation import post_conversation


def main(ctx, subject, state, message, operation_id, operation_started_at):
    return post_conversation(ctx, subject, state, message, operation_id)
