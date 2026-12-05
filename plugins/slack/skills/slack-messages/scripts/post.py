from slack_api import post


def main(ctx, channel, text, thread_ts="", operation_id=""):
    return post(ctx, channel, text, thread_ts, operation_id)
