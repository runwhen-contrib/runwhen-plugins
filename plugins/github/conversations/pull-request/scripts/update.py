from pr_conversation import publish


def main(ctx, subject, state, message, operation_id):
    return publish(ctx, subject, state, message, operation_id)
