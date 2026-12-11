"""Interactive server-side token entry; never put credentials in command arguments or stdout."""

import os
from getpass import getpass
from pathlib import Path


def main():
    path = Path.home() / ".config/mymoney/cloudflare-api-token"
    if path.exists():
        raise SystemExit("Token file already exists; it was not overwritten.")
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    path.parent.chmod(0o700)
    token = getpass("Cloudflare API token: ").strip()
    if len(token) < 20 or any(c.isspace() for c in token):
        raise SystemExit("Token entry was empty or invalid; nothing was saved.")
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "w") as out:
        out.write(token)
    print("Cloudflare token saved securely. The value was not displayed.")


if __name__ == "__main__":
    main()
