from github_api import read_pr


def main(ctx, repository, number, head_sha="", expected_base_sha=""):
    return read_pr(ctx, repository, number, head_sha, expected_base_sha)
