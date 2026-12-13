from slack_api import notify


def main(ctx, channel, text):
    return notify(ctx, channel, text)
