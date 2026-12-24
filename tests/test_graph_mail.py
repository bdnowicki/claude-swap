"""`graph_mail`: the Microsoft sign-in and the inbox behind it.

Microsoft is a server on a loopback port that checks the requests as the real
endpoints do; the browser is a function that follows the link.
"""
import base64
import hashlib
import json
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit

import pytest

from claude_swap import dpapi, graph_mail
from claude_swap.exceptions import SignInError

APP = "11111111-2222-3333-4444-555555555555"
TENANT = "example.com"
ME = "me@example.com"
SECRETS = ("the-code", "refresh-1", "refresh-2", "access-1", "access-2")


def _message(message_id, sender="a@example.com", to=(ME,), html=""):
    return {
        "id": message_id,
        "from": {"emailAddress": {"name": "x", "address": sender}},
        "toRecipients": [{"emailAddress": {"address": a}} for a in to],
        "body": {"contentType": "html", "content": html},
    }


class Microsoft:
    """The token endpoint and one mailbox."""

    def __init__(self):
        self.mail = []  # newest first
        self.issued = 0
        self.challenge = None  # set by the browser, as /authorize would
        self.redirect_uri = None
        self.refusal = None  # (status, body) for the token endpoint
        self.graph_error = None  # (status, body)
        self.requests = []
        microsoft = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"])).decode()
                self._answer(*microsoft._token(self.path, dict(parse_qsl(body))))

            def do_GET(self):
                self._answer(*microsoft._graph(self.path, self.headers))

            def _answer(self, status, body):
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self._http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._http.daemon_threads = True
        self.url = f"http://127.0.0.1:{self._http.server_port}"
        threading.Thread(target=self._http.serve_forever, daemon=True).start()

    def close(self):
        self._http.shutdown()
        self._http.server_close()

    def _token(self, path, form):
        self.requests.append(form["grant_type"])
        assert path == f"/{TENANT}/oauth2/v2.0/token"
        assert form["client_id"] == APP
        if self.refusal:
            return self.refusal
        if form["grant_type"] == "authorization_code":
            digest = hashlib.sha256(form["code_verifier"].encode()).digest()
            assert base64.urlsafe_b64encode(digest).decode().rstrip("=") == self.challenge
            assert (form["code"], form["redirect_uri"]) == ("the-code", self.redirect_uri)
        else:
            assert form["refresh_token"] == f"refresh-{self.issued}"
        self.issued += 1
        claims = base64.urlsafe_b64encode(
            json.dumps({"preferred_username": ME}).encode()
        ).decode().rstrip("=")
        return 200, {
            "access_token": f"access-{self.issued}",
            "refresh_token": f"refresh-{self.issued}",
            "id_token": f"e30.{claims}.sig",
        }

    def _graph(self, path, headers):
        assert headers["Authorization"] == f"Bearer access-{self.issued}"
        parts = urlsplit(path)
        self.requests.append(unquote(parts.path))
        if self.graph_error:
            return self.graph_error
        query = dict(parse_qsl(parts.query))
        if parts.path == "/v1.0/me/mailFolders/inbox/messages":
            assert query["$orderby"] == "receivedDateTime desc"
            wanted = query["$select"].split(",")
            return 200, {"value": [
                {"id": m["id"]} | {k: m[k] for k in wanted if k in m}
                for m in self.mail[:int(query["$top"])]
            ]}
        message_id = unquote(parts.path.removeprefix("/v1.0/me/messages/"))
        body = next(m["body"] for m in self.mail if m["id"] == message_id)
        return 200, {"id": message_id, query["$select"]: body}


@pytest.fixture
def microsoft(monkeypatch, real_open_no_redirect):
    server = Microsoft()
    monkeypatch.setattr(graph_mail, "_LOGIN_URL", server.url)
    monkeypatch.setattr(graph_mail, "_GRAPH_URL", f"{server.url}/v1.0")
    # Reversed is as good as encrypted for telling whether it was called.
    monkeypatch.setattr(dpapi, "supported", lambda: True)
    monkeypatch.setattr(dpapi, "protect", lambda data: data[::-1])
    monkeypatch.setattr(dpapi, "unprotect", lambda data: data[::-1])
    yield server
    server.close()


@pytest.fixture
def browser(microsoft, monkeypatch):
    """The person's browser. ``answer`` is what Microsoft sends it back with;
    ``before`` are requests something else makes to the port first."""

    class Browser:
        answer = {"code": "the-code"}
        before = ()
        opened = None
        statuses = []

        def __call__(self, link):
            self.opened = dict(parse_qsl(urlsplit(link).query))
            self.path = urlsplit(link).path
            microsoft.challenge = self.opened["code_challenge"]
            microsoft.redirect_uri = self.opened["redirect_uri"]
            self.statuses = []
            threading.Thread(target=self._come_back, daemon=True).start()
            return True

        def _come_back(self):
            answers = [*self.before, {"state": self.opened["state"], **self.answer}]
            port = urlsplit(self.opened["redirect_uri"]).port
            opener = urllib.request.build_opener()
            for answer in answers:
                try:
                    with opener.open(
                        f"http://127.0.0.1:{port}/?{urlencode(answer)}", timeout=10
                    ) as response:
                        self.statuses.append((response.status, response.read()))
                except urllib.error.HTTPError as e:
                    self.statuses.append((e.code, e.read()))

    browser = Browser()
    monkeypatch.setattr(graph_mail.webbrowser, "open", browser)
    return browser


def test_connecting_keeps_encrypted_access_to_the_mailbox(
    microsoft, browser, tmp_path, capsys
):
    mailbox = graph_mail.connect(tmp_path, APP, TENANT)

    assert mailbox == graph_mail.Mailbox(APP, TENANT, ME)
    assert graph_mail.connected(tmp_path) == mailbox
    assert browser.path == f"/{TENANT}/oauth2/v2.0/authorize"
    assert browser.opened["scope"].split() == [
        "https://graph.microsoft.com/Mail.Read", "offline_access", "openid", "profile",
    ]
    assert browser.opened["redirect_uri"].startswith("http://localhost:")
    assert browser.opened["code_challenge_method"] == "S256"
    stored = (tmp_path / "mailbox.json").read_text()
    out, err = capsys.readouterr()
    for secret in SECRETS:
        assert secret not in stored + out + err


def test_only_microsofts_answer_is_taken(microsoft, browser, tmp_path):
    browser.before = (
        {"code": "planted"}, {"code": "planted", "state": "guess"}, {},
    )
    graph_mail.connect(tmp_path, APP, TENANT)
    assert [status for status, _ in browser.statuses[:3]] == [404, 404, 404]


def test_a_connection_that_sends_nothing_does_not_block_the_answer(
    microsoft, browser, tmp_path
):
    """Browsers open connections ahead of use and may never use them."""
    import socket

    idle = []
    plain_open = browser._come_back

    def come_back():
        port = urlsplit(browser.opened["redirect_uri"]).port
        idle.append(socket.create_connection(("127.0.0.1", port)))
        plain_open()

    browser._come_back = come_back
    graph_mail.connect(tmp_path, APP, TENANT)
    idle[0].close()


def test_a_person_who_declines_leaves_nothing_behind(microsoft, browser, tmp_path):
    browser.answer = {
        "error": "access_denied",
        "error_description": "AADSTS65004: User declined to consent.\r\nTrace ID: abc",
    }
    with pytest.raises(SignInError, match="User declined to consent") as e:
        graph_mail.connect(tmp_path, APP, TENANT)
    assert "Trace" not in str(e.value)
    assert microsoft.requests == []
    assert not list(tmp_path.iterdir())


def test_a_mailbox_that_cannot_be_read_is_not_connected(microsoft, browser, tmp_path):
    microsoft.graph_error = (403, {"error": {"code": "ErrorAccessDenied"}})
    with pytest.raises(SignInError, match="HTTP 403 ErrorAccessDenied"):
        graph_mail.connect(tmp_path, APP, TENANT)
    assert graph_mail.connected(tmp_path) is None


def test_waiting_for_the_person_ends(microsoft, monkeypatch, tmp_path):
    monkeypatch.setattr(graph_mail.webbrowser, "open", lambda link: False)
    monkeypatch.setattr(graph_mail, "_CONSENT_SECONDS", 0.1)
    monkeypatch.setattr(graph_mail._Redirect, "timeout", 0.05)
    with pytest.raises(SignInError, match="not finished in time"):
        graph_mail.connect(tmp_path, APP, TENANT)


def test_connecting_is_refused_where_nothing_can_encrypt_the_access(
    monkeypatch, tmp_path
):
    monkeypatch.setattr(dpapi, "supported", lambda: False)
    with pytest.raises(SignInError, match="only available on Windows"):
        graph_mail.connect(tmp_path, APP, TENANT)


def test_each_use_replaces_the_stored_access(microsoft, browser, tmp_path):
    graph_mail.connect(tmp_path, APP, TENANT)
    before = (tmp_path / "mailbox.json").read_text()

    graph_mail.open_inbox(tmp_path)

    assert (tmp_path / "mailbox.json").read_text() != before
    # The server accepts only the newest one.
    graph_mail.open_inbox(tmp_path)
    assert graph_mail.connected(tmp_path).account == ME


def test_the_inbox_lists_senders_and_recipients(microsoft, browser, tmp_path):
    microsoft.mail = [
        _message("new/+=", sender="No-Reply@Mail.Anthropic.com",
                 to=("Me@Example.com", "b@example.com")),
        {"id": "draft"},
    ]
    graph_mail.connect(tmp_path, APP, TENANT)

    messages = graph_mail.open_inbox(tmp_path).newest()

    assert messages == [
        graph_mail.Message(
            "new/+=", "no-reply@mail.anthropic.com",
            frozenset({"me@example.com", "b@example.com"}),
        ),
        graph_mail.Message("draft", "", frozenset()),
    ]


def test_the_links_of_a_message_are_read_from_its_html(microsoft, browser, tmp_path):
    microsoft.mail = [_message("a/b+c=", html=(
        '<p><a name="top">x</a><A HREF="https://x.example/?a=1&amp;b=2">x</A>'
        '<a class="b" href="https://y.example/#t">y</a> https://z.example/'
    ))]
    graph_mail.connect(tmp_path, APP, TENANT)

    links = graph_mail.open_inbox(tmp_path).links("a/b+c=")

    assert links == ["https://x.example/?a=1&b=2", "https://y.example/#t"]
    assert microsoft.requests[-1] == "/v1.0/me/messages/a/b+c="


def test_access_microsoft_no_longer_accepts_says_how_to_renew_it(
    microsoft, browser, tmp_path
):
    graph_mail.connect(tmp_path, APP, TENANT)
    microsoft.refusal = (400, {
        "error": "invalid_grant",
        "error_description": "AADSTS700082: The refresh token has expired. "
        "Trace ID: 0 Correlation ID: 1",
    })
    with pytest.raises(SignInError) as e:
        graph_mail.open_inbox(tmp_path)
    assert str(e.value) == (
        "Microsoft refused the sign-in: AADSTS700082: The refresh token has "
        "expired. Connect it again: cswap mail connect"
    )
    assert graph_mail.connected(tmp_path) is not None


@pytest.mark.parametrize("status, body", [(503, {}), (302, {}), (500, ["odd"])])
def test_a_service_in_trouble_is_not_a_refusal(
    microsoft, browser, tmp_path, status, body
):
    graph_mail.connect(tmp_path, APP, TENANT)
    microsoft.refusal = (status, body)
    with pytest.raises(SignInError, match=f"HTTP {status}") as e:
        graph_mail.open_inbox(tmp_path)
    assert "mail connect" not in str(e.value)


def test_disconnecting_forgets_the_mailbox(microsoft, browser, tmp_path):
    graph_mail.connect(tmp_path, APP, TENANT)
    assert graph_mail.disconnect(tmp_path) is True
    assert graph_mail.connected(tmp_path) is None
    assert graph_mail.disconnect(tmp_path) is False
    with pytest.raises(SignInError, match="no mailbox is connected"):
        graph_mail.open_inbox(tmp_path)


@pytest.mark.parametrize("content", ["", "[]", "{}", '{"clientId": "x"}', "\x00"])
def test_a_damaged_file_reads_as_not_connected(tmp_path, content):
    (tmp_path / "mailbox.json").write_text(content)
    assert graph_mail.connected(tmp_path) is None


@pytest.mark.skipif(not dpapi.supported(), reason="Windows only")
def test_windows_encrypts_for_this_user():
    secret = b"a refresh token \x00\xff"
    protected = dpapi.protect(secret)
    assert secret not in protected
    assert dpapi.unprotect(protected) == secret
    with pytest.raises(OSError):
        dpapi.unprotect(b"not protected by anyone")
