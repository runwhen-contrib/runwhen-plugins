from github_api import read_pr


def main(ctx, repository, number, head_sha=""):
    return read_pr(ctx, repository, number, head_sha)
