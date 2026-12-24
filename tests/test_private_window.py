"""`private_window`: a link opened in a private window of an installed browser."""
import sys
from pathlib import Path

import pytest

from claude_swap import private_window
from claude_swap.exceptions import SignInError

LINK = "https://claude.com/cai/oauth/authorize?code=true&state=s"


@pytest.fixture
def windows(monkeypatch, tmp_path: Path):
    """A Windows machine without browsers; call it to install one."""
    monkeypatch.setattr(private_window.sys, "platform", "win32")
    for name in private_window._INSTALL_ROOTS:
        root = tmp_path / name.strip("()").replace("(", "-")
        root.mkdir()
        monkeypatch.setenv(name, str(root))

    def install(root_name: str, relative: str) -> str:
        import os

        path = os.path.join(os.environ[root_name], relative)
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_bytes(b"")
        return path

    return install


@pytest.fixture
def started(monkeypatch):
    calls = []
    monkeypatch.setattr(
        private_window.subprocess, "Popen",
        lambda argv, **kwargs: calls.append((argv, kwargs)),
    )
    return calls


def test_the_first_installed_browser_opens_the_link_privately(windows, started):
    chrome, edge = private_window._BROWSERS[0], private_window._BROWSERS[1]
    path = windows("PROGRAMFILES(X86)", edge[0])
    private_window.open_link(LINK)
    assert started[-1][0] == [path, "--inprivate", LINK]

    path = windows("LOCALAPPDATA", chrome[0])
    private_window.open_link(LINK)
    assert started[-1][0] == [path, "--incognito", LINK]


def test_the_browser_keeps_nothing_of_the_sign_in(windows, started, monkeypatch, tmp_path):
    """Its working directory would hold the scratch directory open, and its
    environment would point what it starts at a profile that is gone."""
    windows("PROGRAMFILES", private_window._BROWSERS[0][0])
    monkeypatch.chdir(tmp_path)
    for name in ("CLAUDE_CONFIG_DIR", "ANTHROPIC_CONFIG_DIR", "BROWSER"):
        monkeypatch.setenv(name, str(tmp_path))
    monkeypatch.setenv("KEPT", "1")

    private_window.open_link(LINK)

    kwargs = started[0][1]
    assert kwargs["cwd"] == Path.home() != tmp_path
    assert kwargs["env"]["KEPT"] == "1"
    assert not {"CLAUDE_CONFIG_DIR", "ANTHROPIC_CONFIG_DIR", "BROWSER"} & kwargs["env"].keys()


@pytest.mark.parametrize("link", ["", "--load-extension=x", "http://claude.ai/", "file:///c:/x"])
def test_only_https_links_are_opened(windows, started, link):
    windows("PROGRAMFILES", private_window._BROWSERS[0][0])
    with pytest.raises(SignInError, match="https"):
        private_window.open_link(link)
    assert started == []


def test_no_browser_is_reported(windows):
    with pytest.raises(SignInError, match="none was found"):
        private_window.find_browser()


def test_other_platforms_are_refused(monkeypatch):
    monkeypatch.setattr(private_window.sys, "platform", "linux")
    with pytest.raises(SignInError, match="only available on Windows"):
        private_window.find_browser()


def test_the_entry_point_opens_the_last_argument(monkeypatch):
    opened = []
    monkeypatch.setattr(private_window, "open_link", opened.append)
    assert private_window.main([LINK]) == 0
    assert opened == [LINK]


def test_the_entry_point_fails_quietly(windows, capsys):
    assert private_window.main([LINK]) == 1
    assert private_window.main([]) == 1
    assert capsys.readouterr() == ("", "")


def test_the_browser_command_quotes_the_interpreter(monkeypatch):
    monkeypatch.setattr(sys, "executable", r"C:\Program Files\py\python.exe")
    assert private_window.browser_command() == (
        r'"C:\Program Files\py\python.exe" -P -m claude_swap.private_window'
    )
