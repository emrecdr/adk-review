"""One-time GitHub Copilot login for the reviewer.

`adk-review-login`, or `uv run adk-review-login` in the checkout. Copilot is the arm
with no API key. GitHub's OAuth device flow prints a URL
and a short code; you approve it in a browser; the token is cached on disk,
after which the reviewer runs unattended. LiteLLM ships this flow but polls
for only sixty seconds per code, which is shorter than walking to a browser,
so this script runs the same flow with GitHub's own window (about fifteen
minutes), using LiteLLM's endpoints, client id, headers and token file so the
reviewer reads the result exactly as if LiteLLM had written it. A module of the package, so `uv tool install`
puts the command on `PATH` beside `adk-review`: measured by walking a first run, the refusal once named a script
of the checkout, which an installed reviewer has no way to run.
"""

from __future__ import annotations

import argparse
import contextlib
import os
import ssl
import sys
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any, NoReturn

import truststore
from dotenv import dotenv_values

from .core.verdict import EXIT_INTERRUPTED
from .judge.settings import LOGIN_ADDRESSES, copilot_key, pin_copilot_dir, wrong_address

# The token's path as the reviewer reads it, one spelling for both, from the module that reads the environment and
# builds nothing: the engine is not imported for a one-time login.
from .judge.settings import copilot_token as token_path

# Certificates through the operating system's store, as the reviewer verifies them (see `judge/config.py`).
truststore.inject_into_ssl()

ROOT = Path(__file__).resolve().parents[1]
#: How long the login waits for one answer of GitHub's, in seconds. Read by review, and reproduced: LiteLLM's requests
#: waited 600 s a try, and behind an address that never answered the login said nothing for ten minutes.
ANSWER_TIMEOUT_S = 30


def keep_private(token: Path) -> None:
    """The token, the key LiteLLM caches beside it, and their folder, readable by their owner alone. Measured before:
    written with the default umask, both token files were 0644 in a 0755 folder, readable by every account on the
    machine. No other file of the folder is touched: it is any folder `GITHUB_COPILOT_TOKEN_DIR` names, a home folder
    among them, where a script would lose its execute bit. The files first, and a folder this account does not own,
    `/tmp` say, keeps the modes its owner set: read by an audit, and reproduced, its refusal came first, and ended a
    login that worked in a traceback, both files left readable by every account."""
    for path in (token, token.parent / copilot_key().name):  # the key beside the token, as LiteLLM keeps it
        if path.is_file():
            path.chmod(0o600)
    with contextlib.suppress(OSError):
        token.parent.chmod(0o700)


def unreachable(exc: Exception) -> int:
    """GitHub could not be reached: the reason, and the fix where the reason is a certificate, known by the kind of an
    error under this one, since each system words it in its own way. Measured on a company Windows machine: the proxy
    re-signs HTTPS with a root certificate Windows trusts and Python's own list does not, so `uv` installed everything
    and the first request to GitHub ended in a traceback."""
    print(f"[copilot] GitHub could not be reached: {exc}", file=sys.stderr)
    below: BaseException | None = exc
    while below is not None and not isinstance(below, ssl.SSLCertVerificationError):
        below = below.__cause__ or below.__context__
    if below is not None:
        print(
            "[copilot] a proxy on this network re-signs HTTPS: point Python at its root certificate with "
            'SSL_CERT_FILE, a PEM bundle that holds it ("Configuration" in GUIDE.md says so), then run this again',
            file=sys.stderr,
        )
    return 1


def no_answer(status: int) -> int:
    """GitHub's token address answered a poll with what is no JSON object: its own page for an outage, or a proxy's,
    with any status. Read by review, and reproduced: the reply was read as JSON under a guard for a lost network
    alone, and one such page ended the login in a traceback. The address is named where `.env` or the shell sets it,
    an enterprise tenant's: a wrong one answers with a page too."""
    print(f"[copilot] GitHub answered HTTP {status} with no JSON: an outage's page, or a proxy's", file=sys.stderr)
    if os.getenv("GITHUB_COPILOT_ACCESS_TOKEN_URL"):
        print("[copilot] GITHUB_COPILOT_ACCESS_TOKEN_URL names the address that answered. Check it", file=sys.stderr)
    print("[copilot] no token was cached. Run this again", file=sys.stderr)
    return 1


def _code(auth: Any) -> Mapping[str, Any] | int:
    """GitHub's code for the person to enter, or the exit code where there is none: GitHub was not reached, or an
    address the login asks is none a request can go to. Read by review, and reproduced: the token's address was asked
    only after the person had approved the code, and a mistyped one ended the login in a traceback."""
    from litellm.llms.github_copilot.common_utils import GetDeviceCodeError

    if why := wrong_address({name: os.environ.get(name) for name in LOGIN_ADDRESSES}):
        print(f"[copilot] {why}", file=sys.stderr)
        return 1
    try:
        return auth._get_device_code()  # LiteLLM's request: its client id, its headers
    except GetDeviceCodeError as exc:
        return unreachable(exc)


def _polled(client: Any, url: str, headers: Mapping[str, str], body: Mapping[str, str]) -> dict[str, Any] | int:
    """GitHub's answer to one poll, the JSON object it sends, or the exit code where there is none: the network went
    away between two polls, or the reply is no JSON object."""
    import httpx

    try:
        reply = client.post(url, headers=headers, json=body)
    except httpx.HTTPError as exc:
        return unreachable(exc)
    try:
        data = reply.json()
    except ValueError:  # a page where GitHub's JSON would be
        data = None
    return data if isinstance(data, dict) else no_answer(reply.status_code)


class _Parser(argparse.ArgumentParser):
    """argparse's, its every error ending with where to look next, as the review's own does. Its own copy: the login
    imports nothing of the reviewer's, so a reviewer that cannot load still lets a person log in."""

    def error(self, message: str) -> NoReturn:
        super().error(f"{message}\n{self.prog}: --help lists every flag")


def main(argv: list[str]) -> int:
    # Every file this process makes is its owner's alone from its first byte: LiteLLM writes the token with the default
    # umask, and measured, it stayed readable by every account for the network exchange before `keep_private` ran.
    os.umask(0o077)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # a Windows console is not UTF-8 by default
    # A flag it does not know, `--help` among them, stops here, never a login: measured, `--help` began one.
    parser = _Parser(prog="adk-review-login", description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--force", action="store_true", help="log in again although a token is cached")
    args = parser.parse_args(argv)
    if not _endpoints_from_env():
        return 1
    token = token_path()
    if token.is_file() and token.stat().st_size and not args.force:  # an empty file is no token, to the reviewer too
        # Read by an audit: a token another tool cached stayed readable by every account. A folder not this
        # account's own keeps the modes its owner set.
        with contextlib.suppress(OSError):
            keep_private(token)
        print(f"[copilot] already authenticated: {token}")
        print("[copilot] re-authenticate with: adk-review-login --force")
        return 0
    # Else LiteLLM asks the network for its price list as it is imported. Its own reading of a checkout's `.env` stays
    # on, unlike in a review: it is what brings the login the SSL_CERT_FILE and the proxy named there.
    os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")
    import httpx
    import litellm
    from litellm.llms.github_copilot.authenticator import (
        DEFAULT_GITHUB_ACCESS_TOKEN_URL,
        DEFAULT_GITHUB_CLIENT_ID,
        Authenticator,
    )

    # LiteLLM reads the folder as written, one `~` as a folder named so, and its import read a checkout's `.env` again,
    # each blank line of it with the rest.
    pin_copilot_dir()
    litellm.request_timeout = ANSWER_TIMEOUT_S  # of its two requests, for the code and for the key, which name none
    auth = Authenticator()
    info = _code(auth)
    if isinstance(info, int):
        return info
    expires_in = _seconds(info, "expires_in", 900)
    interval = _seconds(info, "interval", 5)
    # Flushed: with stdout redirected to a file, a buffered code would sit unseen until the flow ended.
    print(f"[copilot] open {info['verification_uri']} and enter the code {info['user_code']}", flush=True)
    print(
        f"[copilot] the code is valid for about {expires_in // 60} minutes. Waiting for your approval...\n", flush=True
    )

    url = os.getenv("GITHUB_COPILOT_ACCESS_TOKEN_URL", DEFAULT_GITHUB_ACCESS_TOKEN_URL)
    body = {
        "client_id": os.getenv("GITHUB_COPILOT_CLIENT_ID", DEFAULT_GITHUB_CLIENT_ID),
        "device_code": info["device_code"],
        "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
    }
    deadline = time.monotonic() + expires_in
    with httpx.Client(timeout=ANSWER_TIMEOUT_S) as client:
        while time.monotonic() < deadline:
            time.sleep(interval)
            data = _polled(client, url, auth._get_github_headers(), body)
            if isinstance(data, int):
                return data
            if access_token := data.get("access_token"):
                return _stored(auth, token, access_token)
            error = data.get("error")
            if error == "slow_down":
                interval += 5
            elif error != "authorization_pending":
                print(f"[copilot] GitHub answered {error!r}: {data.get('error_description', '')}", file=sys.stderr)
                return 1
    print("[copilot] the code expired before you approved it. Run this again", file=sys.stderr)
    return 1


def _endpoints_from_env() -> bool:
    """Read of `.env` what names Copilot's endpoints, an enterprise tenant's say, the shell winning over the file as it
    does for the reviewer. False, said, where the file is not UTF-8."""
    try:
        for key, value in dotenv_values(ROOT / ".env").items():
            if key.startswith("GITHUB_COPILOT_") and value:
                os.environ.setdefault(key, value)
    except UnicodeDecodeError:
        print(
            "[copilot] the central .env is not UTF-8. Save it as UTF-8: Windows PowerShell 5.1's `>` writes UTF-16",
            file=sys.stderr,
        )
        return False
    return True


def _seconds(info: Mapping[str, object], key: str, default: int) -> int:
    """A count of seconds GitHub's device-code reply names, or `default` where it names none. Read as the integer GitHub
    sends, never converted: LiteLLM 1.106.0 types the reply's extra keys as `object`, where 1.105.1 typed them `str`."""
    value = info.get(key)
    return value if type(value) is int else default


def _stored(auth: Any, token: Path, access_token: str) -> int:
    """Keep GitHub's token, and exchange it once now, so a failure shows here and not in a review: exit 0; or 1 where
    Copilot serves the account no key, the token then removed, since the reviewer would read it as ready, and where the
    token or its key cannot be written, both then left as they were."""
    from litellm.llms.github_copilot.common_utils import GetAPIKeyError

    try:
        auth._ensure_token_dir()
        # The key cached for the token before, another account's after `--force`, would answer the exchange in this
        # one's place: read by an audit, and reproduced, calls went on billed to the account logged in before. It goes
        # first, so a file that cannot be written leaves both as they were: read by the branch's review, a key the
        # folder kept stood beside a new token, and a token this account could not write was removed.
        Path(auth.api_key_file).unlink(missing_ok=True)
        token.write_text(access_token, encoding="utf-8")
    except OSError as exc:
        return _unwritable(exc, token)
    try:
        auth.get_api_key()
    except KeyboardInterrupt:  # read by review: a token no key was had for read as ready, to the next login too
        token.unlink(missing_ok=True)
        raise
    except GetAPIKeyError as exc:  # GitHub knows the account; Copilot serves it no key
        token.unlink()
        print(f"[copilot] GitHub signed you in, but Copilot gave no key: {exc}", file=sys.stderr)
        print(
            "[copilot] usually that account has no Copilot seat. A proxy that blocks api.github.com, or an outage "
            "there, reads the same. Run this again with an account that has one, or once api.github.com answers",
            file=sys.stderr,
        )
        return 1
    keep_private(token)
    print(f"[copilot] done: token cached at {token}")
    return 0


def _unwritable(exc: OSError, token: Path) -> int:
    """Exit 1, said, where the token or its key cannot be written, the file named. Read by an audit, and reproduced: a
    folder this account cannot write ended the login in a traceback, after the person had approved it at GitHub."""
    print(f"[copilot] could not write {exc.filename or token}: {exc.strerror or exc}", file=sys.stderr)
    print(
        "[copilot] make it writable, or set GITHUB_COPILOT_TOKEN_DIR to a folder you own. Then run this again",
        file=sys.stderr,
    )
    return 1


def run() -> int:
    """The process boundary of the installed `adk-review-login`. Ctrl-C, as while it waits for the person's approval, is
    one sentence and 130, as the review says it: read by an audit, it ended in a traceback."""
    try:
        return main(sys.argv[1:])
    except KeyboardInterrupt:
        print("[copilot] interrupted: no new token was cached. Run this again", file=sys.stderr)
        return EXIT_INTERRUPTED


if __name__ == "__main__":
    raise SystemExit(run())
