from pr_review_delivery import reply_threads


def main(ctx, subject, replies, operation_id, operation_started_at):
    return reply_threads(ctx, subject, replies, operation_id)
