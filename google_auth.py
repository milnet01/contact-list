#!/usr/bin/env python3
"""Standalone Google OAuth authentication for Contact List.

Uses InstalledAppFlow (Desktop client) which opens a browser,
handles the callback on a temporary local port, and saves the token.
"""
from __future__ import annotations

import os
import sys
import webbrowser

import browser

# Single source of truth for the OAuth scope (CL-0033, INV-5): importing it here
# means this standalone auth script can never request a different scope than the
# app's sync code. google_sync pulls in the app's own modules and libraries
# (phonenumbers, Pillow) at import, so this script needs the same environment as
# the app.
from config import Config, ensure_private_dir, write_private_text
from google_sync import SCOPES

CREDS_FILE = Config.GOOGLE_CREDENTIALS_FILE
TOKEN_FILE = Config.GOOGLE_TOKEN_FILE

# The name run_local_server is told to open the sign-in page with.
_BROWSER_NAME = 'contact-list'


class _OpenUrl(webbrowser.BaseBrowser):
    """Opens the sign-in page through browser.open_url, which on the Linux
    download starts xdg-open without the bundle's library path. Stdlib
    webbrowser would inherit that path and can die (CL-0143)."""

    def open(self, url: str, new: int = 0, autoraise: bool = True) -> bool:
        browser.open_url(url)
        return True


def main() -> int:
    if not os.path.isfile(CREDS_FILE):
        print(f'Error: credentials file not found at {CREDS_FILE}', file=sys.stderr)
        print('Download Desktop OAuth credentials from Google Cloud Console.', file=sys.stderr)
        return 1

    from google_auth_oauthlib.flow import InstalledAppFlow

    flow = InstalledAppFlow.from_client_secrets_file(CREDS_FILE, SCOPES)
    webbrowser.register(_BROWSER_NAME, None, _OpenUrl(_BROWSER_NAME))
    # 127.0.0.1, not the default "localhost": the name can resolve elsewhere
    # (RFC 8252 §8.3), the reason the app itself binds 127.0.0.1 (CL-0141).
    creds = flow.run_local_server(
        host='127.0.0.1', port=0, open_browser=True, browser=_BROWSER_NAME)

    ensure_private_dir(os.path.dirname(TOKEN_FILE))
    write_private_text(TOKEN_FILE, creds.to_json())

    print('Authenticated successfully. You can close this window.')
    return 0


if __name__ == '__main__':
    sys.exit(main())
