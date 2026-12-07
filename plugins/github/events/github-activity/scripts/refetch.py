from github_api import activity


def main(ctx, ref):
    return {"events": activity(ctx, ref)}
