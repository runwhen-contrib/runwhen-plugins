from snow_conversation import post_conversation


def main(ctx, subject, state, message, operation_id):
    return post_conversation(ctx, subject, state, message, operation_id)
