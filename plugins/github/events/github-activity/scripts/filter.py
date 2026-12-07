from github_api import review_filter


def main(
    ctx,
    event,
    auto_review=True,
    review_on_push=True,
    include_drafts=False,
    base_branches=None,
    title_contains="",
    body_contains="",
    ignore_title_keywords=None,
):
    return {
        "decision": review_filter(
            event,
            auto_review,
            review_on_push,
            include_drafts,
            base_branches or [],
            title_contains,
            body_contains,
            ignore_title_keywords or [],
        )
    }
