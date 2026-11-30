"""Set (or change) the passphrase for the remote connector's sign-in page.

Run one of:
  uv run set_passphrase.py --generate   # recommended: makes a strong one and shows it once to copy
  uv run set_passphrase.py              # type your own (hidden, twice)

Only a scrypt hash is written to .env (REMOTE_PASSPHRASE_HASH). Setting a new passphrase also
clears any sign-in lockout. Already-connected devices stay signed in; delete data/oauth.sqlite3
to sign everything out. Restart the server afterwards (scripts/restart_remote.ps1).
"""

from __future__ import annotations

import getpass
import re
import secrets
import sqlite3
import sys

from common import config
from oauth.passphrase import hash_passphrase

MIN_LEN = 12


def generate() -> str:
    # 4 groups of 5 characters, no look-alike characters: easy to read, ~100 bits
    alphabet = "abcdefghjkmnpqrstuvwxyz23456789"
    return "-".join("".join(secrets.choice(alphabet) for _ in range(5)) for _ in range(4))


def save(passphrase: str) -> None:
    line = f"REMOTE_PASSPHRASE_HASH={hash_passphrase(passphrase.strip())}"
    env = config.PROJECT_DIR / ".env"
    text = env.read_text(encoding="utf-8") if env.exists() else ""
    if re.search(r"^REMOTE_PASSPHRASE_HASH=.*$", text, flags=re.M):
        text = re.sub(r"^REMOTE_PASSPHRASE_HASH=.*$", lambda _: line, text, flags=re.M)
    else:
        text = text.rstrip("\n") + "\n\n# Remote connector sign-in (hash only)\n" + line + "\n"
    env.write_text(text, encoding="utf-8")
    db = config.DATA_DIR / "oauth.sqlite3"
    if db.exists():
        con = sqlite3.connect(db)
        con.execute("CREATE TABLE IF NOT EXISTS failures (ts REAL NOT NULL)")
        con.execute("DELETE FROM failures")
        con.commit()
        con.close()


def main(argv: list[str]) -> int:
    if "--generate" in argv:
        p = generate()
        save(p)
        print("\nYour new passphrase (shown once; copy it into your password manager now):\n")
        print(f"    {p}\n")
        print("Saved (hash only). Any sign-in lockout was cleared.")
        return 0
    print(f"Choose a passphrase of at least {MIN_LEN} characters. Tip: use --generate instead.")
    p1 = getpass.getpass("Passphrase (hidden): ").strip()
    if len(p1) < MIN_LEN:
        print(f"Too short; use at least {MIN_LEN} characters.")
        return 1
    if getpass.getpass("Again: ").strip() != p1:
        print("They didn't match. Nothing was changed.")
        return 1
    save(p1)
    print("Saved. Any sign-in lockout was cleared.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
