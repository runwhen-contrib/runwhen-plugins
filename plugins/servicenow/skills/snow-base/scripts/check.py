import os

from snow_base.check import check


def main(ctx, rules, principal=""):
    return check(ctx, list(rules), os.environ.get("SNOW_USERNAME") or principal)
