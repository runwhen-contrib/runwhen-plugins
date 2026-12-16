"""Reconcile one sticky report per author and one Check Run per named revision."""

import hashlib
import json
import os
import re

import github_conversation_api as github
from runwhen_capability.rwerrors import RwError

CHECK_NAME = "RunWhen review"
COMMENT_LIMIT = 65536


def digest(*values):
    encoded = json.dumps(values, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(encoded.encode()).hexdigest()


def marker(kind, *values):
    return "<!-- runwhen-" + kind + ":" + digest(*values) + " -->"


def author_identity(author):
    if author is None:
        return "default", CHECK_NAME
    if (
        not isinstance(author, dict)
        or not isinstance(author.get("id"), str)
        or not author["id"].strip()
    ):
        raise RwError("invalid_input", "A conversation author needs a nonempty ID")
    if len(author["id"]) > 255:
        raise RwError("invalid_input", "Conversation author ID exceeds 255 characters")
    name = author.get("name", "")
    if not isinstance(name, str) or len(name) > 255:
        raise RwError("invalid_input", "Conversation author name exceeds 255 characters")
    return author["id"], CHECK_NAME + (" (" + name + ")" if name else "")


def message_text(message, operation_id):
    if not isinstance(operation_id, str) or not operation_id.strip() or len(operation_id) > 255:
        raise RwError("invalid_input", "A bounded stable operation ID is required")
    if not isinstance(message, dict) or message.get("kind") not in ("progress", "final"):
        raise RwError("invalid_input", "Conversation message kind must be progress or final")
    text = message.get("text")
    if not isinstance(text, str) or not text.strip() or len(text) > 1000000:
        raise RwError("invalid_input", "PR conversation text must contain 1-1000000 characters")
    outcome = message.get("outcome", "neutral")
    if outcome not in ("success", "neutral", "cancelled") or (
        "outcome" in message and message["kind"] != "final"
    ):
        raise RwError("invalid_input", "Outcome is allowed only on a final message")
    return text


def subject_identity(subject, state):
    if not isinstance(state, dict):
        raise RwError("invalid_input", "Conversation state must be an object")
    if not isinstance(subject, dict) or subject.get("type") != "pull-request":
        raise RwError("invalid_input", "Use a pull-request conversation subject")
    key = subject.get("key")
    parts = key.rsplit("/", 1) if isinstance(key, str) else []
    if len(parts) != 2:
        raise RwError("invalid_input", "Use an owner/repository/number conversation key")
    repo, number = github.repository(parts[0]), github.identifier(parts[1])
    owner, name = repo.split("/")
    installation = github.identifier(os.environ.get("GITHUB_INSTALLATION_ID"))
    identity = {"installation": installation, "owner": owner, "repo": name, "number": number}
    for field, value in identity.items():
        if field in state and state[field] != value:
            raise RwError(
                "permission_denied", "Conversation state belongs to another PR or installation"
            )
    return repo, number, identity


def current_pr(ctx, repo, number):
    current = github.call(ctx, f"/repos/{repo}/pulls/{number}")
    canonical = github.repository(((current.get("base") or {}).get("repo") or {}).get("full_name"))
    if canonical.lower() != repo.lower() or str(current.get("number")) != number:
        raise RwError("permission_denied", "Conversation key belongs to another pull request")
    github._sha((current.get("head") or {}).get("sha"))
    return current


def inventory(ctx, path, setting):
    values = []
    for page in range(1, getattr(ctx.settings, setting) + 1):
        result, headers = github.call(ctx, path + f"?per_page=100&page={page}", paginate=True)
        if not isinstance(result, list):
            raise RwError("internal", "GitHub inventory invalid")
        values.extend(result)
        if 'rel="next"' not in headers.get("link", ""):
            return values
    raise RwError("invalid_input", "GitHub inventory exceeds bounded scan; reconcile before retry")


def owned_match(values, token):
    bot = github.identifier(os.environ.get("GITHUB_BOT_USER_ID"))
    found = [
        v
        for v in values
        if str((v.get("user") or {}).get("id")) == bot and token in (v.get("body") or "")
    ]
    if len(found) > 1:
        raise RwError("invalid_input", "Duplicate conversation objects require reconciliation")
    return found[0] if found else None


def bounded_report(text, suffix, run_link, limit=COMMENT_LIMIT):
    budget = limit - len(suffix)
    if len(text) <= budget:
        return text + suffix
    # Static check details are expendable before findings. The harness folds them
    # into a collapsed section; leave the run link when that section is removed.
    trimmed = re.sub(
        r"<details>\s*<summary>Static checks</summary>.*?</details>",
        "",
        text,
        flags=re.DOTALL | re.IGNORECASE,
    )
    link = "\n\nFull report: " + run_link if run_link else "\n\n[Report truncated]"
    return trimmed[: budget - len(link)] + link + suffix


def open_conversation(ctx, target, message, operation_id):
    repo = github.repository(str(target.get("owner", "")) + "/" + str(target.get("repo", "")))
    number = github.identifier(target.get("number"))
    current = current_pr(ctx, repo, number)
    canonical = github.repository(current["base"]["repo"]["full_name"])
    owner, name = canonical.split("/")
    result = publish(
        ctx, {"type": "pull-request", "key": f"{canonical}/{number}"}, {}, message, operation_id
    )
    return {**result, "keyFields": {"owner": owner, "repo": name, "number": number}}


def find_check(ctx, repo, revision, external_id):
    found = []
    for page in range(1, ctx.settings.max_check_pages + 1):
        doc = github.call(
            ctx,
            f"/repos/{repo}/commits/{revision}/check-runs?filter=all&per_page=100&page={page}",
        )
        values, total = doc.get("check_runs"), doc.get("total_count")
        if (
            not isinstance(values, list)
            or not isinstance(total, int)
            or isinstance(total, bool)
            or total < 0
        ):
            raise RwError("internal", "GitHub Check Run inventory invalid")
        matches = [
            v
            for v in values
            if str((v.get("app") or {}).get("id"))
            == github.identifier(os.environ.get("GITHUB_APP_ID"))
            and v.get("external_id") == external_id
        ]
        found.extend(matches)
        if len(found) > 1:
            raise RwError("invalid_input", "Duplicate conversation checks require reconciliation")
        if page * 100 >= total:
            return github._check_owned(found[0], revision) if found else None
    raise RwError("invalid_input", "GitHub Check Run inventory exceeds bounded scan")


def publish(ctx, subject, state, message, operation_id):
    text = message_text(message, operation_id)
    repo, number, identity = subject_identity(subject, state)
    author, name = author_identity(message.get("author"))
    revision = github._sha(message["revision"]) if "revision" in message else None
    current = current_pr(ctx, repo, number)
    key = subject["key"]
    sticky_marker = marker("pr-conversation", key, author)
    operation = marker("operation", operation_id)
    suffix = "\n\n" + sticky_marker + "\n" + operation
    if revision:
        suffix += "\n<!-- runwhen-revision:" + revision + " -->"
        suffix += "\n<!-- runwhen-message:" + message["kind"] + " -->"
    run_link = (message.get("links") or {}).get("continue", "")
    body = bounded_report(text, suffix, run_link)
    comments = inventory(ctx, f"/repos/{repo}/issues/{number}/comments", "max_status_pages")
    comment = owned_match(comments, sticky_marker)
    objects = []
    # A late revision may settle its check, but never replace the current report.
    can_comment = not current.get("locked") and (not revision or current["head"]["sha"] == revision)
    if can_comment and revision and message["kind"] == "progress" and comment:
        previous = comment.get("body") or ""
        if (
            "<!-- runwhen-revision:" + revision + " -->" in previous
            and "<!-- runwhen-message:final -->" in previous
        ):
            can_comment = False
    if can_comment:
        refreshed = current_pr(ctx, repo, number)
        can_comment = not refreshed.get("locked") and (
            not revision or refreshed["head"]["sha"] == revision
        )
    if can_comment:
        existed = comment is not None
        if comment is None or comment.get("body") != body:
            path = (
                f"/repos/{repo}/issues/comments/{github.identifier(comment['id'])}"
                if comment
                else f"/repos/{repo}/issues/{number}/comments"
            )
            comment = github.call(
                ctx, path, method="PATCH" if comment else "POST", body={"body": body}, write=True
            )
        if str((comment.get("user") or {}).get("id")) != github.identifier(
            os.environ.get("GITHUB_BOT_USER_ID")
        ):
            raise RwError("permission_denied", "Conversation comment belongs to another bot")
        objects.append(
            github._object(comment, repo, number, "issue", "updated" if existed else "created")
        )
    if revision:
        external_id = "runwhen-conversation:" + digest(key, author, revision)
        check = find_check(ctx, repo, revision, external_id)
        summary = message.get("summary") or text
        title = summary.splitlines()[0].strip()[:255] or name
        check_body = {
            "name": name,
            "status": "completed" if message["kind"] == "final" else "in_progress",
            "output": {
                "title": title,
                "summary": summary[:65535],
                "text": bounded_report(text, "\n\n" + operation, run_link, limit=65535),
            },
        }
        if message["kind"] == "final":
            check_body["conclusion"] = message.get("outcome", "neutral")
        if comment:
            check_body["details_url"] = (
                f"https://github.com/{repo}/pull/{number}#issuecomment-{github.identifier(comment['id'])}"
            )
        matches = (
            check is not None
            and all(check.get(k) == v for k, v in check_body.items() if k != "output")
            and all(
                (check.get("output") or {}).get(k) == v for k, v in check_body["output"].items()
            )
        )
        if check and check.get("status") == "completed" and message["kind"] == "progress":
            matches = True
        if not matches:
            path = (
                f"/repos/{repo}/check-runs/{github.identifier(check['id'])}"
                if check
                else f"/repos/{repo}/check-runs"
            )
            if check is None:
                check_body.update(head_sha=revision, external_id=external_id)
            check = github.call(
                ctx, path, method="PATCH" if check else "POST", body=check_body, write=True
            )
        github._check_owned(check, revision)
        obj = github._check_object(check, repo)
        obj["title"] = name
        objects.append(obj)
    elif current.get("locked"):
        raise RwError(
            "invalid_input", "A locked PR needs a message revision to deliver through its Check Run"
        )
    return {"subject": subject, "state": identity, "objects": objects}
