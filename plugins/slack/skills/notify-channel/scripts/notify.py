from slack_api import open_thread


def main(ctx, channel, text, operation_id):
    result = open_thread(ctx, {"channel": channel}, {"text": text, "kind": "final"}, operation_id)
    return {"objects": result["objects"]}
