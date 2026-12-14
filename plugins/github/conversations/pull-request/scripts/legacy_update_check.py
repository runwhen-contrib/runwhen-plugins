from github_conversation_api import update_check


def main(ctx, id, repository, number, head_sha, status, conclusion="", summary=""):
    return update_check(ctx, id, repository, number, head_sha, status, conclusion, summary)
