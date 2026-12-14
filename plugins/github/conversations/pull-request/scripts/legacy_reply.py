from github_conversation_api import reply


def main(ctx, repository, number, comment_id, text):
    return reply(ctx, repository, number, comment_id, text)
