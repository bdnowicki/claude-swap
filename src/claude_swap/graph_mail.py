"""Read the person's Outlook inbox through Microsoft Graph.

``cswap login --private`` finishes a sign-in from the mail claude.ai sends
(``signin_mail``). This module gives it the inbox. ``connect`` signs the
person in to Microsoft once, in their own browser, and ``Inbox`` reads their
mail afterwards.

The access is delegated: cswap acts as the person who signed in, on that one
mailbox, with the permission ``Mail.Read`` and nothing else. It belongs to an
app registration in the person's own organisation, a public client without a
secret, whose id they pass in. cswap brings none of its own.

The sign-in is the authorization code flow with PKCE. Microsoft sends the
browser back to ``http://localhost`` on a free port, where ``connect`` listens
on 127.0.0.1 for as long as it waits. For that address Microsoft ignores the
port when it compares it with the registered one
(learn.microsoft.com/entra/identity-platform/reply-url).

What is kept is the refresh token, in ``mailbox.json`` in the backup
directory, encrypted for the Windows user (``dpapi``). Each use returns a new
one, which replaces it; after 90 days without use it expires
(learn.microsoft.com/entra/identity-platform/configurable-token-lifetimes) and
the person connects again. Access tokens stay in memory.

This module must not import ``switcher``.
"""

from __future__ import annotations

import base64
import hashlib
import json
import secrets
import time
import urllib.error
import webbrowser
from dataclasses import dataclass
from html.parser import HTMLParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qsl, quote, urlencode, urlsplit
from urllib.request import Request

from claude_swap import dpapi, oauth
from claude_swap.exceptions import SignInError
from claude_swap.fsutil import atomic_write_text, read_text_with_retry
from claude_swap.printer import dimmed

MAILBOX_FILENAME = "mailbox.json"
# Any organisation or personal account the app registration admits. An app
# registered for one organisation only needs that organisation's id instead.
DEFAULT_TENANT = "common"

_LOGIN_URL = "https://login.microsoftonline.com"
_GRAPH_URL = "https://graph.microsoft.com/v1.0"
# offline_access is what yields a refresh token; openid and profile name the
# mailbox that was connected.
_SCOPE = "https://graph.microsoft.com/Mail.Read offline_access openid profile"
_ANSWER_SECONDS = 20.0
_CONSENT_SECONDS = 5 * 60.0
_NEWEST = 15

_PAGE = (
    b"<!doctype html><title>claude-swap</title>"
    b"<p>Go back to the terminal. You can close this tab."
)


@dataclass(frozen=True)
class Mailbox:
    """The connected mailbox and the app registration used to read it."""

    client_id: str
    tenant: str
    account: str


@dataclass(frozen=True)
class Message:
    """What ``signin_mail`` tells mails apart by; addresses in lower case."""

    id: str
    sender: str
    recipients: frozenset[str]


class _Refused(SignInError):
    """Microsoft's sign-in service turned the request down."""


def connected(backup_dir: Path) -> Mailbox | None:
    """The connected mailbox; None when there is none or its file is damaged."""
    stored = _read(backup_dir)
    return stored[0] if stored else None


def connect(backup_dir: Path, client_id: str, tenant: str) -> Mailbox:
    """Have the person sign in to Microsoft, and keep the access they give.

    Nothing is stored before the inbox was read once with it.

    Raises:
        SignInError: not on Windows, the person or Microsoft refused, or the
            sign-in was not finished in time.
        OSError: Microsoft could not be reached, or the file not written.
    """
    if not dpapi.supported():
        raise SignInError("Connecting a mailbox is only available on Windows.")
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(
        hashlib.sha256(verifier.encode()).digest()
    ).decode().rstrip("=")
    with _Redirect(secrets.token_urlsafe(32)) as redirect:
        link = f"{_endpoint(tenant, 'authorize')}?" + urlencode({
            "client_id": client_id,
            "response_type": "code",
            "redirect_uri": redirect.uri,
            "scope": _SCOPE,
            "state": redirect.state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "prompt": "select_account",
        })
        print("Opening Microsoft's sign-in in your browser. Choose the mailbox "
              "the sign-in mails arrive in.")
        print(dimmed(f"If nothing opens, open this link yourself:\n{link}"))
        webbrowser.open(link)
        code = redirect.wait_for_code()
    answer = _token(
        client_id, tenant, grant_type="authorization_code", code=code,
        redirect_uri=redirect.uri, code_verifier=verifier,
    )
    refresh_token = answer.get("refresh_token")
    if not refresh_token:
        raise SignInError("Microsoft gave no lasting access to the mailbox.")
    Inbox(answer["access_token"]).newest()
    mailbox = Mailbox(client_id, tenant, _account(answer))
    _write(backup_dir, mailbox, refresh_token)
    return mailbox


def disconnect(backup_dir: Path) -> bool:
    """Forget the mailbox; False when none was connected."""
    path = backup_dir / MAILBOX_FILENAME
    existed = path.exists()
    path.unlink(missing_ok=True)
    return existed


def open_inbox(backup_dir: Path) -> Inbox:
    """The connected mailbox's inbox, with access for the next hour or so.

    Raises:
        SignInError: none is connected, or Microsoft no longer accepts it.
        OSError: Microsoft could not be reached, or this Windows user cannot
            decrypt the stored access.
    """
    stored = _read(backup_dir)
    if stored is None:
        raise SignInError("no mailbox is connected")
    mailbox, protected = stored
    try:
        answer = _token(
            mailbox.client_id, mailbox.tenant, grant_type="refresh_token",
            refresh_token=dpapi.unprotect(protected).decode(),
        )
    except _Refused as e:
        raise SignInError(f"{e} Connect it again: cswap mail connect") from None
    if answer.get("refresh_token"):
        _write(backup_dir, mailbox, answer["refresh_token"])
    return Inbox(answer["access_token"])


class Inbox:
    """The inbox an access token opens."""

    def __init__(self, access_token: str) -> None:
        self._headers = {
            "Authorization": f"Bearer {access_token}",
            "User-Agent": "claude-swap/1.0",
        }

    def newest(self) -> list[Message]:
        """The newest messages, without their contents."""
        answer = self._get("/me/mailFolders/inbox/messages", {
            "$select": "from,toRecipients",
            "$orderby": "receivedDateTime desc",
            "$top": str(_NEWEST),
        })
        return [
            Message(
                message["id"],
                _address(message.get("from")),
                frozenset(map(_address, message.get("toRecipients") or ())),
            )
            for message in answer["value"]
        ]

    def links(self, message_id: str) -> list[str]:
        """Where the links in a message lead, in order."""
        answer = self._get(
            f"/me/messages/{quote(message_id, safe='')}", {"$select": "body"}
        )
        links = _Links()
        links.feed(answer["body"]["content"])
        links.close()
        return links.found

    def _get(self, path: str, query: dict[str, str]) -> dict:
        request = Request(
            f"{_GRAPH_URL}{path}?{urlencode(query)}", headers=self._headers
        )
        try:
            return _send(request)
        except urllib.error.HTTPError as e:
            code = _error_body(e).get("error")
            code = code.get("code") if isinstance(code, dict) else None
            raise SignInError(
                f"Microsoft Graph answered HTTP {e.code}"
                + (f" {code}" if code else "")
            ) from None


class _Links(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.found: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "a" and (link := dict(attrs).get("href")):
            self.found.append(link)


class _Redirect(ThreadingHTTPServer):
    """Where Microsoft sends the browser back to.

    A thread per connection, because browsers open some they never use.
    """

    daemon_threads = True
    # On Windows it would let another program take over the port.
    allow_reuse_address = False
    # Short, so Ctrl+C is noticed while waiting.
    timeout = 0.5

    def __init__(self, state: str) -> None:
        super().__init__(("127.0.0.1", 0), _RedirectHandler)
        self.state = state
        self.uri = f"http://localhost:{self.server_port}"
        self.answer: dict[str, str] | None = None

    def wait_for_code(self) -> str:
        deadline = time.monotonic() + _CONSENT_SECONDS
        while self.answer is None:
            if time.monotonic() > deadline:
                raise SignInError("The Microsoft sign-in was not finished in time.")
            self.handle_request()
        if not self.answer.get("code"):
            raise _Refused(_reason(self.answer))
        return self.answer["code"]

    def handle_error(self, request, client_address) -> None:
        """A dropped connection is not worth a traceback in the terminal."""


class _RedirectHandler(BaseHTTPRequestHandler):
    server: _Redirect
    timeout = 10

    def do_GET(self) -> None:
        answer = dict(parse_qsl(urlsplit(self.path).query))
        # Anything can call this port; only Microsoft's answer has the state.
        ours = secrets.compare_digest(
            answer.get("state", "").encode(), self.server.state.encode()
        )
        self.send_response(200 if ours else 404)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(_PAGE) if ours else 0))
        self.end_headers()
        if ours:
            self.wfile.write(_PAGE)
            self.server.answer = answer

    def log_message(self, format: str, *args: object) -> None:
        """The request line holds the authorization code."""


def _endpoint(tenant: str, name: str) -> str:
    return f"{_LOGIN_URL}/{quote(tenant, safe='')}/oauth2/v2.0/{name}"


def _token(client_id: str, tenant: str, **grant: str) -> dict:
    request = Request(
        _endpoint(tenant, "token"),
        data=urlencode({"client_id": client_id, "scope": _SCOPE, **grant}).encode(),
        headers={"User-Agent": "claude-swap/1.0"},
    )
    try:
        return _send(request)
    except urllib.error.HTTPError as e:
        if e.code in (400, 401):
            raise _Refused(_reason(_error_body(e))) from None
        raise SignInError(f"Microsoft's sign-in answered HTTP {e.code}.") from None


def _send(request: Request) -> dict:
    with oauth.open_no_redirect(request, _ANSWER_SECONDS) as response:
        return json.load(response)


def _error_body(error: urllib.error.HTTPError) -> dict:
    with error:
        try:
            body = json.load(error)
        except (OSError, ValueError):
            return {}
    return body if isinstance(body, dict) else {}


def _reason(answer: dict) -> str:
    """Microsoft's own explanation, without the trace ids that follow it."""
    text = answer.get("error_description") or answer.get("error")
    if not isinstance(text, str):
        text = "no reason given"
    text = text.partition("Trace ID:")[0].partition("\n")[0].strip()
    return f"Microsoft refused the sign-in: {text}"


def _account(answer: dict) -> str:
    """The address of the mailbox, for display only.

    From the id token's claims. Its signature is not checked: it came straight
    from the token endpoint, and nothing is decided by it.
    """
    try:
        payload = answer["id_token"].split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        return str(claims["preferred_username"])
    except (KeyError, IndexError, AttributeError, TypeError, ValueError):
        return "unknown address"


def _address(entry: object) -> str:
    try:
        return entry["emailAddress"]["address"].lower()
    except (KeyError, TypeError, AttributeError):
        return ""


def _read(backup_dir: Path) -> tuple[Mailbox, bytes] | None:
    try:
        raw = json.loads(read_text_with_retry(backup_dir / MAILBOX_FILENAME))
        return (
            Mailbox(str(raw["clientId"]), str(raw["tenant"]), str(raw["account"])),
            base64.b64decode(raw["refreshToken"]),
        )
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _write(backup_dir: Path, mailbox: Mailbox, refresh_token: str) -> None:
    atomic_write_text(backup_dir / MAILBOX_FILENAME, json.dumps({
        "schemaVersion": 1,
        "clientId": mailbox.client_id,
        "tenant": mailbox.tenant,
        "account": mailbox.account,
        "refreshToken": base64.b64encode(
            dpapi.protect(refresh_token.encode())
        ).decode(),
    }, indent=2) + "\n")
