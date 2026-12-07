from github_api import working_status


def main(ctx, event):
    return working_status(ctx, event)
