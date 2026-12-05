from slack_api import refetch


def main(ctx, ref):
    return {"events": refetch(ctx, ref)}
