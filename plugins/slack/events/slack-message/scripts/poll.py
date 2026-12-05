from slack_api import poll


def main(ctx, cursor=None, filter=None):
    return poll(ctx, cursor, filter)
