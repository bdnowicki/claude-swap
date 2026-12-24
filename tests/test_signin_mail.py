"""`signin_mail`: the mailed sign-in link, found in the connected mailbox."""
import threading
import time

import pytest

from claude_swap import signin_mail
from claude_swap.exceptions import SignInError
from claude_swap.graph_mail import Message

LINK = "https://claude.ai/magic-link#abc123:Yg=="
ANTHROPIC = "no-reply-x@mail.anthropic.com"
ME = "b@example.com"


class Inbox:
    """Stands in for ``graph_mail.Inbox``."""

    def __init__(self):
        self.mail = []  # newest first: (message, links)
        self.polls = 0
        self.read = []
        self.errors = []  # raised by the next reads, one each
        self.down = None  # raised by every read

    def deliver(self, message_id, sender=ANTHROPIC, to=(ME,), links=(LINK,)):
        self.mail.insert(0, (Message(message_id, sender, frozenset(to)), links))

    def newest(self):
        self.polls += 1
        self._fail()
        return [message for message, _ in self.mail]

    def links(self, message_id):
        self.read.append(message_id)
        self._fail()
        return list(next(links for m, links in self.mail if m.id == message_id))

    def _fail(self):
        if self.down:
            raise self.down
        if self.errors:
            raise self.errors.pop(0)


@pytest.fixture
def inbox(monkeypatch, tmp_path):
    monkeypatch.setattr(signin_mail, "POLL_SECONDS", 0.02)
    inbox = Inbox()

    def open_inbox(backup_dir):
        assert backup_dir == tmp_path
        return inbox

    monkeypatch.setattr(signin_mail.graph_mail, "open_inbox", open_inbox)
    return inbox


@pytest.fixture
def watching(inbox, tmp_path):
    return lambda open_link, email=ME: signin_mail.opening_mailed_links(
        tmp_path, email, open_link
    )


def _until(condition):
    deadline = time.monotonic() + 10
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.01)


def _polled_again(inbox, times=2):
    polls = inbox.polls
    _until(lambda: inbox.polls > polls + times)


def test_a_link_mailed_during_the_sign_in_is_opened_once(inbox, watching, capsys):
    inbox.deliver("earlier", links=("https://claude.ai/magic-link#old",))
    opened = []

    with watching(opened.append):
        inbox.deliver("new")
        _until(lambda: opened)
        _polled_again(inbox)

    assert opened == [LINK]
    assert inbox.read == ["new"]
    out, err = capsys.readouterr()
    assert "abc123" not in out + err


def test_a_link_asked_for_again_is_opened_too(inbox, watching):
    opened = []
    with watching(opened.append):
        inbox.deliver("first")
        _until(lambda: len(opened) == 1)
        inbox.deliver("second", links=("https://claude.ai/magic-link#two",))
        _until(lambda: len(opened) == 2)
    assert opened == [LINK, "https://claude.ai/magic-link#two"]


def test_mail_from_others_or_to_another_account_is_not_read(inbox, watching):
    opened = []
    with watching(opened.append, email="B@Example.com"):
        inbox.deliver("m1", sender="x@mail.anthropic.com.evil.example")
        inbox.deliver("m2", sender="mail.anthropic.com@evil.example")
        inbox.deliver("m3", sender="")
        inbox.deliver("m4", to=("other@example.com",))
        inbox.deliver("m5", to=())
        inbox.deliver("real", to=("other@example.com", ME),
                      links=("https://url1.mail.anthropic.com/ls/click?upn=1", LINK, LINK))
        _until(lambda: opened)
        _polled_again(inbox)
    assert opened == [LINK]
    assert inbox.read == ["real"]


@pytest.mark.parametrize("url, expected", [
    (LINK, True),
    ("http://claude.ai/magic-link#t", False),
    ("https://claude.ai/magic-link", False),
    ("https://claude.ai/magic-link/x#t", False),
    ("https://claude.ai.evil.example/magic-link#t", False),
    ("https://claude.ai@evil.example/magic-link#t", False),
    ("https://evil.example/?u=https://claude.ai/magic-link#t", False),
    ("https://[claude.ai/magic-link#t", False),
])
def test_what_counts_as_a_sign_in_link(url, expected):
    assert signin_mail.is_sign_in_link(url) is expected


def test_nothing_is_opened_after_the_sign_in_ended(inbox, watching):
    opened = []
    with watching(opened.append):
        _polled_again(inbox)
    inbox.deliver("late")
    time.sleep(0.2)
    assert opened == []


def test_a_finished_sign_in_waits_for_the_window_to_be_closed(inbox, watching):
    events, started = [], threading.Event()

    def open_link(link):
        started.set()
        time.sleep(0.3)
        events.append("closed")

    with watching(open_link):
        inbox.deliver("new")
        assert started.wait(10)
    events.append("sign-in over")
    assert events == ["closed", "sign-in over"]


def test_a_cancelled_sign_in_does_not_wait(inbox, watching):
    started, release = threading.Event(), threading.Event()

    def open_link(link):
        started.set()
        release.wait(10)

    with pytest.raises(KeyboardInterrupt):
        with watching(open_link):
            inbox.deliver("new")
            assert started.wait(5)
            begun = time.monotonic()
            raise KeyboardInterrupt
    assert time.monotonic() - begun < 5
    release.set()


def test_a_link_that_cannot_be_opened_is_reported_and_the_watch_goes_on(
    inbox, watching, capsys
):
    opened = []

    def open_link(link):
        opened.append(link)
        if len(opened) == 1:
            raise SignInError("no browser")

    with watching(open_link):
        inbox.deliver("first")
        _until(lambda: len(opened) == 1)
        inbox.deliver("second")
        _until(lambda: len(opened) == 2)
    said = "".join(capsys.readouterr())
    assert "could not be opened (no browser)" in said
    assert "abc123" not in said


@pytest.mark.parametrize("error", [
    SignInError("no mailbox is connected"), OSError("unreachable"), KeyError("value"),
])
def test_a_mailbox_that_cannot_be_read_costs_a_warning_not_the_sign_in(
    inbox, watching, capsys, error
):
    inbox.down = error
    ran = []
    with watching(ran.append):
        ran.append("sign-in")
    assert ran == ["sign-in"]
    assert "mailbox could not be read" in "".join(capsys.readouterr())


def test_reads_that_fail_now_and_then_are_made_again(inbox, watching, capsys):
    opened = []
    with watching(opened.append):
        for _ in range(2):
            inbox.errors = [OSError("busy")] * (signin_mail._TRIES - 1)
            _until(lambda: not inbox.errors)
            _polled_again(inbox)
        inbox.deliver("new")
        _until(lambda: opened)
    assert opened == [LINK]
    assert "could not be read" not in "".join(capsys.readouterr())


def test_a_link_is_not_lost_when_the_next_mail_cannot_be_read(inbox, watching):
    links, failures = inbox.links, [OSError("busy")]

    def read(message_id):
        if message_id == "older" and failures:
            raise failures.pop()
        return links(message_id)

    inbox.links = read
    opened = []
    with watching(opened.append):
        inbox.mail = [
            (Message("newer", ANTHROPIC, frozenset({ME})), (LINK,)),
            (Message("older", ANTHROPIC, frozenset({ME})), ()),
        ]
        _until(lambda: opened)
        _polled_again(inbox)
    assert not failures
    assert opened == [LINK]


def test_a_mailbox_that_stops_answering_ends_the_watch_with_a_warning(
    inbox, watching, capsys
):
    said = []
    with watching(lambda link: None):
        inbox.down = SignInError("Microsoft Graph answered HTTP 401")
        _until(lambda: said.append("".join(capsys.readouterr())) or "HTTP 401" in "".join(said))
        polls = inbox.polls
        time.sleep(0.2)
        assert inbox.polls == polls


def test_the_watch_gives_up_after_a_while(inbox, watching, monkeypatch):
    monkeypatch.setattr(signin_mail, "WATCH_SECONDS", 0.1)
    with watching(lambda link: None):
        time.sleep(0.4)
        polls = inbox.polls
        time.sleep(0.2)
        assert inbox.polls == polls
