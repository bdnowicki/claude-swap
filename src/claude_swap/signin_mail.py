"""Find the sign-in link claude.ai mails in the connected mailbox.

Signing in by email sends a link that must be opened in the browser session
that asked for it. ``opening_mailed_links`` watches the inbox ``graph_mail``
reads while a sign-in runs, and opens that link as it arrives.

What is opened is matched on where it leads, not on the wording of the mail:
the sender's domain is ``mail.anthropic.com`` and the link is
``https://claude.ai/magic-link#<token>`` (three mails read on 2026-12-24). The
mail must be addressed to the account being signed in, because one mailbox can
receive the mail of several: an alias stays in the recipients (seen in the
same mails). The messages already in the inbox when the sign-in starts are
left alone; no clocks are compared. A forged mail could only sign the private
window in to another account, which ``login_account`` then refuses to store.

The link is a login while it is valid (ten minutes, once). It is never printed
or logged.
"""

from __future__ import annotations

import http.client
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit

from claude_swap import graph_mail
from claude_swap.exceptions import SignInError
from claude_swap.printer import warning

POLL_SECONDS = 3.0
# A sign-in left waiting in a terminal must not poll the mailbox for days.
WATCH_SECONDS = 15 * 60.0
# How many reads in a row may fail before the watch ends: one that fails now
# and then is normal over the internet.
_TRIES = 5
# How long a finished sign-in waits for ``open_link``, which may still be
# closing the browser window.
_FINISH_SECONDS = 15.0

_SENDER_DOMAIN = "mail.anthropic.com"

# What a service that is unreachable or answers something else raises.
# ValueError covers JSON and text that do not decode.
_FAILURES = (
    SignInError, OSError, http.client.HTTPException,
    ValueError, KeyError, TypeError, AttributeError,
)


@contextmanager
def opening_mailed_links(
    backup_dir: Path, email: str, open_link: Callable[[str], None]
) -> Iterator[None]:
    """While the block runs, pass new sign-in links for ``email`` to ``open_link``.

    The inbox is read once before the block starts, so a mail the sign-in
    causes is always a new one. A mailbox that cannot be read costs a warning
    and never the sign-in: the person can open the mail.
    """
    try:
        inbox = graph_mail.open_inbox(backup_dir)
        seen = {message.id for message in inbox.newest()}
    except _FAILURES as e:
        _warn("The mailbox could not be read", e)
        yield
        return
    stop = threading.Event()
    opening = threading.Event()
    watch = threading.Thread(
        target=_watch,
        args=(inbox, email.lower(), seen, open_link, stop, opening),
        name="signin-mail",
        daemon=True,
    )
    watch.start()
    try:
        yield
    except BaseException:
        stop.set()
        raise
    # The thread checks ``stop`` before it opens anything, so it is waited for
    # only when it is in the middle of that.
    stop.set()
    if opening.is_set():
        watch.join(_FINISH_SECONDS)


def _watch(
    inbox: graph_mail.Inbox,
    email: str,
    seen: set[str],
    open_link: Callable[[str], None],
    stop: threading.Event,
    opening: threading.Event,
) -> None:
    deadline = time.monotonic() + WATCH_SECONDS
    failures = 0
    while not stop.wait(POLL_SECONDS) and time.monotonic() < deadline:
        try:
            links = _new_links(inbox, email, seen)
        except _FAILURES as e:
            failures += 1
            if failures < _TRIES:
                continue
            if not stop.is_set():
                print()
                _warn("The mailbox could not be read", e)
            return
        failures = 0
        for link in links:
            if stop.is_set():
                return
            opening.set()
            try:
                open_link(link)
            except (SignInError, OSError) as e:
                print()
                _warn("The link from the mail could not be opened", e)
            finally:
                opening.clear()


def _new_links(inbox: graph_mail.Inbox, email: str, seen: set[str]) -> list[str]:
    """The sign-in links in messages not ``seen`` yet, one per mail. They
    count as seen once all were read, so a failed read is made again."""
    fresh = [message for message in inbox.newest() if message.id not in seen]
    links = []
    for message in fresh:
        if (
            message.sender.rpartition("@")[2] == _SENDER_DOMAIN
            and email in message.recipients
        ):
            links += [u for u in inbox.links(message.id) if is_sign_in_link(u)][:1]
    seen.update(message.id for message in fresh)
    return links


def is_sign_in_link(url: str) -> bool:
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    return (
        parts.scheme == "https"
        and parts.netloc == "claude.ai"
        and parts.path == "/magic-link"
        and bool(parts.fragment)
    )


def _warn(problem: str, error: Exception) -> None:
    detail = str(error) or type(error).__name__
    warning(
        f"{problem} ({detail}). Open the link from the mail in the same "
        "private window yourself."
    )
