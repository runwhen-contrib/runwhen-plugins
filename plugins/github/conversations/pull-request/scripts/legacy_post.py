from github_conversation_api import post


def main(ctx, repository, number, text):
    return post(ctx, repository, number, text)
