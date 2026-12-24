"""Finish a private sign-in in the browser window, once its link was mailed.

The mailed link does not sign the browser in by itself. Its page shows a
six-digit code to enter in the tab the sign-in began in, and that tab then
asks whether Claude Code may use the account (seen on claude.ai on
2026-12-24). ``open_mailed_link`` opens the link and does the rest:
``signin_page.ps1`` reads the code, enters it, approves the access and closes
the two tabs.

The tabs are closed once the browser shows the page Claude Code sends it to
with the sign-in in hand; before that, closing them could cut the way back.
They are closed because a private window left open stays signed in, and the
next private sign-in would use that account. Other tabs in the window are left
alone, and then so is the window.

It works through Windows UI Automation, the interface screen readers use, on
the browser window the person is signing in with. That window is found by the
link's page and nothing outside it is touched. A field or button is used only
when it is recognised, and the access is approved only on the page that names
Claude Code and the account's own address. Anything else, a check for
automated browsers included, is left on screen for the person, who is told
what is left to do. The page is recognised by its English texts.

Asking for the mail, the step before this one, is the person's: that is where
the sign-in page checks who is there.
"""

from __future__ import annotations

import logging
import os
import subprocess
from pathlib import Path

from claude_swap import private_window
from claude_swap.printer import dimmed

_logger = logging.getLogger("claude-swap")

_ORIGIN = "https://claude.ai"
_SUCCESS = "https://platform.claude.com/oauth/code/success"
_SCRIPT = Path(__file__).with_name("signin_page.ps1")
# More than the waits in the script add up to.
_TIMEOUT_SECONDS = 180.0
_CREATE_NO_WINDOW = 0x08000000

# Read from standard input, so no execution policy for script files applies.
_POWERSHELL = (
    "powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
    "& ([scriptblock]::Create([Console]::In.ReadToEnd()))",
)


def open_mailed_link(link: str, email: str) -> None:
    """Open ``link`` in the private window and finish the sign-in there.

    Raises:
        SignInError, OSError: the link could not be opened.
    """
    private_window.open_link(link)
    # Claude Code's prompt is waiting on the current line.
    print(f"\n{dimmed('Opened the sign-in link from the mail.')}")
    outcome = finish(email)
    _logger.info("Finishing the sign-in in the browser: %s", outcome)
    if outcome == "left-open":
        print(dimmed(
            "The private window is still open. Close it before the next sign-in: "
            "it stays signed in to claude.ai."
        ))
    elif outcome != "done":
        print(
            "Finish in the browser: copy the code from the new tab into the tab "
            "the sign-in began in, then choose Authorize."
        )


def finish(email: str, origin: str = _ORIGIN, success: str = _SUCCESS) -> str:
    """Enter the code, approve the access and close the window; what came of
    it, in one word.

    ``done``; ``left-open`` when the access was approved and the window is
    still there; or how far it got: ``no-code``, ``no-field``, ``no-verify``,
    ``no-consent``, ``not-authorized``, ``failed``. Never raises, because the
    person can always finish by hand.
    """
    try:
        result = subprocess.run(
            _POWERSHELL,
            input=_SCRIPT.read_text(encoding="utf-8"),
            env=os.environ | {
                "CSWAP_SIGNIN_EMAIL": email,
                "CSWAP_SIGNIN_ORIGIN": origin,
                "CSWAP_SIGNIN_SUCCESS": success,
            },
            capture_output=True,
            text=True,
            errors="replace",
            timeout=_TIMEOUT_SECONDS,
            creationflags=_CREATE_NO_WINDOW,
        )
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return "failed"
    return result.stdout.strip() or "failed"
