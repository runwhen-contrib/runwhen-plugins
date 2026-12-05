from slack_api import account_link


def main(ctx, actor_id, sign_in_url):
    return account_link(ctx, actor_id, sign_in_url)
