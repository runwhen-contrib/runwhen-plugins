"""Mark public git access explicitly, without reading or producing a token."""

import os


def main(env=None):
    env = os.environ if env is None else env
    with open(env["RW_AUTH_OUT_ENV"], "w", encoding="utf-8") as handle:
        handle.write("GIT_AUTH_METHOD=public\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
