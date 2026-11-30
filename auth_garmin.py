"""One-time Garmin Connect login.

Run:  uv run auth_garmin.py

Asks for your Garmin email and password (and an MFA code if Garmin sends one), then saves
session tokens to ~/.garminconnect/garmin_tokens.json. The password is used only for this
login and is never written to disk. Run it again whenever the server says the Garmin
session expired.
"""

from __future__ import annotations

import getpass
import os
import sys

from common import config


def main() -> int:
    from garminconnect import (Garmin, GarminConnectAuthenticationError, GarminConnectConnectionError,
                               GarminConnectTooManyRequestsError)

    token_dir = config.GARMIN_TOKEN_DIR
    print("Garmin Connect login. Your password is not stored; only session tokens are saved to")
    print(f"  {token_dir}\n")
    email = input("Garmin email: ").strip()
    password = getpass.getpass("Garmin password (hidden): ")
    if not email or not password:
        print("Email and password are required.")
        return 1

    os.makedirs(token_dir, exist_ok=True)
    garmin = Garmin(email=email, password=password,
                    prompt_mfa=lambda: input("MFA code from Garmin (email/app): ").strip())
    try:
        garmin.login(token_dir)
    except GarminConnectAuthenticationError as exc:
        print(f"Login failed: {exc}\nCheck your email/password and try again.")
        return 1
    except GarminConnectTooManyRequestsError:
        print("Garmin is rate-limiting logins (HTTP 429). Wait an hour or two, then try again.")
        return 1
    except GarminConnectConnectionError as exc:
        print(f"Could not reach Garmin: {exc}")
        return 1
    finally:
        password = None  # noqa: F841  (drop the reference as soon as we're done)

    token_file = os.path.join(token_dir, "garmin_tokens.json")
    if not os.path.exists(token_file):
        garmin.client.dump(token_dir)
    name = None
    try:
        name = garmin.get_full_name()
    except Exception:
        pass
    print(f"Logged in{' as ' + name if name else ''}. Tokens saved to {token_file}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
