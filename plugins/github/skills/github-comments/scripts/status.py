from github_api import working_status


def main(ctx, event, status=None):
    return working_status(ctx, event, status)
