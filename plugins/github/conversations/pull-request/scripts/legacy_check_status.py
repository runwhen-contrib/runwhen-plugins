from github_conversation_api import check_status


def main(ctx, event, status):
    return check_status(ctx, event, status)
