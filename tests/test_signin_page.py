"""`signin_page`: finishing a sign-in in the browser window it began in.

The script itself needs a desktop and a browser, so what is tested here is how
it is started and what its answers lead to.
"""
import subprocess
from types import SimpleNamespace

import pytest

from claude_swap import signin_page
from claude_swap.exceptions import SignInError

LINK = "https://claude.ai/magic-link#secret-token"
ME = "b@example.com"


@pytest.fixture
def powershell(monkeypatch):
    calls = []

    def run(command, **kwargs):
        calls.append((command, kwargs))
        if isinstance(run.answer, Exception):
            raise run.answer
        return SimpleNamespace(stdout=run.answer)

    run.answer, run.calls = "done\r\n", calls
    monkeypatch.setattr(signin_page.subprocess, "run", run)
    return run


@pytest.fixture
def opened(monkeypatch):
    links = []
    monkeypatch.setattr(signin_page.private_window, "open_link", links.append)
    return links


def test_the_script_gets_the_address_but_never_the_link(powershell, opened, capsys, caplog):
    with caplog.at_level("INFO", logger="claude-swap"):
        signin_page.open_mailed_link(LINK, ME)

    assert opened == [LINK]
    [(command, kwargs)] = powershell.calls
    assert kwargs["env"]["CSWAP_SIGNIN_EMAIL"] == ME
    assert kwargs["env"]["CSWAP_SIGNIN_ORIGIN"] == "https://claude.ai"
    assert kwargs["env"]["CSWAP_SIGNIN_SUCCESS"].startswith("https://platform.claude.com/")
    assert "Authorize" in kwargs["input"]
    out = "".join(capsys.readouterr())
    assert "Opened the sign-in link" in out and "Finish in the browser" not in out
    everything = out + caplog.text + repr(command) + kwargs["input"] + repr(kwargs["env"])
    assert "secret-token" not in everything


def test_a_window_left_open_is_mentioned_but_nothing_is_left_to_approve(
    powershell, opened, capsys
):
    powershell.answer = "left-open\r\n"
    signin_page.open_mailed_link(LINK, ME)
    out = capsys.readouterr().out
    assert "still open" in out and "Authorize" not in out


@pytest.mark.parametrize("answer", [
    "no-code\r\n", "no-consent\r\n", "", OSError("no powershell"),
    subprocess.TimeoutExpired("powershell.exe", 1),
])
def test_anything_short_of_done_tells_the_person_what_is_left(
    powershell, opened, capsys, answer
):
    powershell.answer = answer
    signin_page.open_mailed_link(LINK, ME)
    assert "then choose Authorize" in capsys.readouterr().out


def test_a_link_that_cannot_be_opened_is_not_followed_up(powershell, monkeypatch):
    def refuse(link):
        raise SignInError("no browser")

    monkeypatch.setattr(signin_page.private_window, "open_link", refuse)
    with pytest.raises(SignInError):
        signin_page.open_mailed_link(LINK, ME)
    assert powershell.calls == []
