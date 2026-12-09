"""Test helper run INSIDE the event-bridge container (piped over stdin by conftest.in_bridge),
which is the only place holding the webhook token. Never shipped in an image.

    python - post <token|none|wrong> '<webhook json>'   -> '<http status> <body>'
"""

import os
import sys
import urllib.error
import urllib.request

URL = "http://127.0.0.1:8001/events"
TIMEOUT_S = 30


def main() -> None:
    _, mode, body = sys.argv[1], sys.argv[2], sys.argv[3]
    headers = {"Content-Type": "application/json"}
    if mode == "token":
        headers["Authorization"] = f"Bearer {os.environ['RUSTFS_WEBHOOK_TOKEN']}"
    elif mode == "wrong":
        headers["Authorization"] = "Bearer not-the-token"
    req = urllib.request.Request(URL, data=body.encode(), headers=headers, method="POST")  # noqa: S310
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:  # noqa: S310
            sys.stdout.write(f"{resp.status} {resp.read().decode()}")
    except urllib.error.HTTPError as err:
        sys.stdout.write(f"{err.code} {err.read().decode()}")


if __name__ == "__main__":
    main()
