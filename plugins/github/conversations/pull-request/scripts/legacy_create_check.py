from github_conversation_api import create_check


def main(ctx, repository, number, head_sha, external_id="", expected_base_sha=""):
    return create_check(ctx, repository, number, head_sha, external_id, expected_base_sha)
