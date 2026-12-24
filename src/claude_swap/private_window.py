"""Open a link in a private window of an installed browser (Windows).

``cswap login --private`` signs an account in where no other claude.ai session
exists, without the person moving links and codes around. Claude Code hands the
sign-in link to the program ``$BROWSER`` names, and this module is that
program: ``browser_command`` is the variable's value, ``main`` its entry point.

Measured with Claude Code 2.1.357 on Windows: ``$BROWSER`` may be a quoted
path followed by arguments, a path with a space included, and the link comes
as one more argument. It is not the link Claude Code prints: its
``redirect_uri`` is a port on localhost that Claude Code listens on, so the
approved sign-in returns there and no code is pasted.

The browser is the person's own, started as they would start it: the sign-in
page checks for automated browsers when it is asked for the mail, and that step
is the person's. ``signin_page`` can do the ones after it. Two links opened one
after the other share a session for as long as the first private window is
open, which is what lets the mailed link (``signin_mail``) finish the sign-in
the first link began.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from claude_swap.exceptions import SignInError

_DETACHED_PROCESS = 0x00000008
_CREATE_NEW_PROCESS_GROUP = 0x00000200

# In order of preference: where the browser is installed, below any of
# _INSTALL_ROOTS, and its switch for a private window.
_BROWSERS = (
    (r"Google\Chrome\Application\chrome.exe", "--incognito"),
    (r"Microsoft\Edge\Application\msedge.exe", "--inprivate"),
    (r"Mozilla Firefox\firefox.exe", "-private-window"),
)
_INSTALL_ROOTS = ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA")

# Set for Claude Code's scratch sign-in; a browser that outlives it must not
# hand them on to what it starts.
_SIGN_IN_ENV = ("CLAUDE_CONFIG_DIR", "ANTHROPIC_CONFIG_DIR", "BROWSER")


def find_browser() -> tuple[str, str]:
    """The browser to use and its private-window switch.

    Raises:
        SignInError: not on Windows, or none of the known browsers is there.
    """
    if sys.platform != "win32":
        raise SignInError("--private is only available on Windows.")
    roots = [os.environ[name] for name in _INSTALL_ROOTS if os.environ.get(name)]
    for relative, switch in _BROWSERS:
        for root in roots:
            path = os.path.join(root, relative)
            if os.path.isfile(path):
                return path, switch
    raise SignInError(
        "--private needs Chrome, Edge or Firefox, and none was found. Run "
        "cswap login without it and open the printed link yourself."
    )


def browser_command() -> str:
    """The ``$BROWSER`` value that makes Claude Code open links through here.

    ``-P`` keeps the directory Claude Code runs in off the import path.
    """
    return f'"{sys.executable}" -P -m claude_swap.private_window'


def open_link(url: str) -> None:
    """Open ``url`` in a private window and return at once.

    The browser gets the home directory to run in: Windows cannot delete a
    directory a process runs in, and the sign-in's scratch directory is
    deleted while the browser is still open.

    Raises:
        SignInError: ``url`` is not an https link, or there is no browser.
        OSError: the browser did not start.
    """
    if not url.startswith("https://"):
        raise SignInError("Refusing to open something that is not an https link.")
    browser, switch = find_browser()
    subprocess.Popen(
        [browser, switch, url],
        cwd=Path.home(),
        env={k: v for k, v in os.environ.items() if k not in _SIGN_IN_ENV},
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=_DETACHED_PROCESS | _CREATE_NEW_PROCESS_GROUP,
    )


def main(argv: list[str]) -> int:
    """``$BROWSER`` entry point: the link is the last argument."""
    try:
        open_link(argv[-1] if argv else "")
    except (SignInError, OSError):
        # Nobody reads this process's output. Claude Code's printed link and
        # its prompt for a code are still there to finish the sign-in with.
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
