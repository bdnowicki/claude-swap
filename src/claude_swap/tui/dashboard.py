"""Dashboard: static account overview on top, a nested action menu below.

The accounts panel is the monitor (active account full-size, others as
one-line minis); the arrow keys drive the *menu*, not the accounts. Anything
account-targeted opens a context of its own:

- ``s`` / menu "Switch account" → :class:`SwitchScreen` — every account
  full-size, Enter switches, pops back.
- ``w`` / menu "Watch accounts" / ``cswap watch`` → :class:`WatchScreen` —
  the same full cards but read-only: a live monitor. ``s`` arms selection
  (cursor appears on the active account), Enter switches and *stays
  watching*, Esc disarms.
- "Remove account", "Disable / enable account" and "Alias & name" nest into
  a submenu listing the accounts.

On the account lists ``d`` disables or re-enables the highlighted account
and ``a`` opens its alias & name form. The switch screen's cursor is always
live, so they act at once; the watch screen has none while monitoring, so
their first press there arms one (see :class:`WatchScreen`). Neither
switches anything, and both stay put afterwards so several accounts can be
edited in a row.

``o`` arms reorder mode on either list: ``-``/``+`` then move the selected
account one place up or down (the accounts trade slot numbers, so their
numeric shortcuts move with them) and Enter is inert, so the keys that
reorder and the key that switches are never live at the same time.

Mouse: a single click on an account only moves the cursor to it; a *double*
click switches to that account. Nothing account-changing hangs off one click.

No global command palette: actions live where their context is.
"""

from __future__ import annotations

from functools import partial
from typing import TYPE_CHECKING, Callable

from textual.app import ComposeResult
from textual.binding import Binding
from textual.screen import Screen
from textual.widgets import Footer, ListView, Static

from claude_swap.models import AccountsSnapshot
from claude_swap.tui.widgets import AccountItem, AccountsPanel, MenuItem

if TYPE_CHECKING:
    from claude_swap.tui.app import CswapApp

FLASH_S = 1.5  # how long a just-refreshed row stays highlighted

# The two per-account edits the lists offer on their cursor (`d`, `a`). Gated
# together: wherever one is live, so is the other.
_ACCOUNT_EDITS = frozenset({"toggle_disabled_highlighted", "edit_identity_highlighted"})

# The watch screen's three Enter bindings, by the selection intent each serves.
_ENTER_INTENTS = {
    "select_highlighted": "switch",
    "enter_toggle_disabled": "disable",
    "enter_edit_identity": "identity",
}

MenuEntries = list[tuple[str, str]]  # (label, action_id)

_BACK = ("← back", "back")


class DashboardScreen(Screen):
    BINDINGS = [
        Binding("s", "open_switch", "Switch accounts"),
        Binding("w", "app.open_watch", "Watch"),
        Binding("escape,left", "menu_back", "Back", show=False),
        Binding("q", "app.quit", "Quit"),
        # Power shortcuts; the menu is the discoverable path.
        Binding("g", "app.open_auto", "Auto view", show=False),
        Binding("f", "app.refresh_full", "Refresh usage", show=False),
        Binding("j", "cursor_down", show=False),
        Binding("k", "cursor_up", show=False),
    ]

    app: "CswapApp"

    def __init__(self) -> None:
        super().__init__()
        # Stack of (title, entries); depth 1 = root menu.
        self._menu_stack: list[tuple[str, MenuEntries]] = []

    def compose(self) -> ComposeResult:
        yield AccountsPanel(id="accounts-panel")
        yield Static("", id="menu-title")
        yield ListView(id="menu")
        yield Footer()

    async def on_mount(self) -> None:
        self.query_one("#menu", ListView).focus()
        await self._push_menu("menu", self._root_entries())

    # -- menu plumbing --------------------------------------------------------

    def _root_entries(self) -> MenuEntries:
        # No "Refresh" entry: every view auto-refreshes, so a menu item would
        # wrongly imply the user has to. `f` stays as a hidden escape hatch.
        return [
            ("Switch account…", "switch"),
            ("Watch accounts", "watch"),
            ("Auto-switch view", "auto"),
            ("Add account…", "add-menu"),
            ("Disable / enable account…", "disable-menu"),
            ("Alias & name…", "identity-menu"),
            ("Remove account…", "remove-menu"),
            ("Theme…", "theme-menu"),
            ("Quit", "quit"),
        ]

    def _add_entries(self) -> MenuEntries:
        return [
            ("Sign in to another account…", "add-signin"),
            ("From current Claude Code login", "add-login"),
            ("From a setup-token / API key…", "add-token"),
            _BACK,
        ]

    def _remove_entries(self) -> MenuEntries:
        snap = self.app.snapshot
        entries: MenuEntries = [
            (
                f"{acc.number}  {acc.label}"
                + (f"  [{acc.display_tag}]" if self.app.tag_shown(acc) else ""),
                f"remove:{acc.number}",
            )
            for acc in (snap.accounts if snap else ())
        ]
        entries.append(_BACK)
        return entries

    def _disable_entries(self) -> MenuEntries:
        """One row per account, labelled with its current state and the action
        selecting it will take (enable a disabled one, disable an active one)."""
        snap = self.app.snapshot
        entries: MenuEntries = []
        for acc in (snap.accounts if snap else ()):
            action = "→ enable" if acc.disabled else "→ disable"
            state = "  (disabled)" if acc.disabled else ""
            entries.append(
                (f"{acc.number}  {acc.label}{state}   {action}", f"disable:{acc.number}")
            )
        entries.append(_BACK)
        return entries

    def _identity_entries(self) -> MenuEntries:
        """One row per account; selecting it opens that account's form."""
        snap = self.app.snapshot
        entries: MenuEntries = [
            (f"{acc.number}  {acc.label}  [{acc.display_tag}]", f"identity:{acc.number}")
            for acc in (snap.accounts if snap else ())
        ]
        entries.append(_BACK)
        return entries

    def _theme_entries(self) -> MenuEntries:
        """dark / light / auto, with the active setting marked."""
        current = self.app._theme_name
        entries: MenuEntries = [
            (f"{'●' if name == current else ' '} {name}", f"theme:{name}")
            for name in ("dark", "light", "auto")
        ]
        entries.append(_BACK)
        return entries

    async def _push_menu(self, title: str, entries: MenuEntries) -> None:
        self._menu_stack.append((title, entries))
        await self._render_menu()

    async def _pop_menu(self) -> None:
        if len(self._menu_stack) > 1:
            self._menu_stack.pop()
            await self._render_menu()

    async def _render_menu(self) -> None:
        title, entries = self._menu_stack[-1]
        crumb = " › ".join(t for t, _ in self._menu_stack)
        self.query_one("#menu-title", Static).update(crumb)
        menu = self.query_one("#menu", ListView)
        await menu.clear()
        await menu.extend(
            MenuItem(label, action_id, muted=(action_id == "back"))
            for label, action_id in entries
        )
        menu.index = 0

    async def on_list_view_selected(self, event: ListView.Selected) -> None:
        item = event.item
        if isinstance(item, MenuItem):
            await self._dispatch(item.action_id)

    async def _dispatch(self, action_id: str) -> None:
        app = self.app
        actions: dict[str, Callable[[], None]] = {
            "switch": self.action_open_switch,
            "watch": app.action_open_watch,
            "auto": app.action_open_auto,
            "add-signin": app.action_add_signin,
            "add-login": app.action_add_current,
            "add-token": app.action_add_token,
            "quit": app.exit,
        }
        if action_id == "back":
            await self._pop_menu()
        elif action_id == "add-menu":
            await self._push_menu("add account", self._add_entries())
        elif action_id == "remove-menu":
            await self._push_menu("remove account", self._remove_entries())
        elif action_id.startswith("remove:"):
            number = action_id.split(":", 1)[1]
            snap = app.snapshot
            email = next(
                (a.email for a in (snap.accounts if snap else ()) if a.number == number),
                "?",
            )
            app.confirm_remove(number, email)
        elif action_id == "theme-menu":
            await self._push_menu("theme", self._theme_entries())
        elif action_id.startswith("theme:"):
            name = action_id.split(":", 1)[1]
            app.apply_theme(name)
            app.notify(f"Theme: {name}")
            await self._pop_menu()
        elif action_id == "disable-menu":
            await self._push_menu("disable / enable", self._disable_entries())
        elif action_id.startswith("disable:"):
            number = action_id.split(":", 1)[1]
            app.do_toggle_disabled(number)
            await self._pop_menu()
        elif action_id == "identity-menu":
            await self._push_menu("alias & name", self._identity_entries())
        elif action_id.startswith("identity:"):
            number = action_id.split(":", 1)[1]
            app.edit_identity(number)
            await self._pop_menu()
        else:
            actions[action_id]()

    # -- actions ----------------------------------------------------------------

    def action_open_switch(self) -> None:
        if not isinstance(self.app.screen, SwitchScreen):
            self.app.push_screen(SwitchScreen())

    async def action_menu_back(self) -> None:
        await self._pop_menu()

    def action_cursor_down(self) -> None:
        self.query_one("#menu", ListView).action_cursor_down()

    def action_cursor_up(self) -> None:
        self.query_one("#menu", ListView).action_cursor_up()


class AccountListScreen(Screen):
    """Shared machinery: a live ListView of full account cards.

    Subclasses decide what the cursor does — :class:`SwitchScreen` is
    selection-first, :class:`WatchScreen` is a monitor that can arm
    selection on demand.
    """

    app: "CswapApp"

    _ORDER_TITLE = "reorder · -/+ move the selected account · esc done"

    def __init__(self) -> None:
        super().__init__()
        self._numbers: list[str] = []
        self._stamps: dict[str, float | None] = {}
        self._ordering = False

    def compose(self) -> ComposeResult:
        yield Static("", id="list-title")
        yield ListView(id="accounts")
        yield Footer()

    def on_mount(self) -> None:
        self.watch(self.app, "snapshot", self._on_snapshot)

    async def _on_snapshot(self, snap: AccountsSnapshot | None) -> None:
        if snap is None:
            return
        listview = self.query_one("#accounts", ListView)
        numbers = [acc.number for acc in snap.accounts]
        if numbers != self._numbers:
            first_build = not self._numbers
            previous = listview.index
            await listview.clear()
            await listview.extend(AccountItem(acc) for acc in snap.accounts)
            self._numbers = numbers
            listview.index = (
                self._index_after_build(snap, first_build, previous)
                if numbers
                else None
            )
        else:
            for item, acc in zip(listview.query(AccountItem), snap.accounts):
                item.set_account(acc)
        self._flash_updated(snap, listview)

    def _index_after_build(
        self, snap: AccountsSnapshot, first_build: bool, previous: int | None
    ) -> int | None:
        """Where the cursor lands after the list is (re)built."""
        if first_build:
            return self._active_index(snap)
        return min(previous or 0, len(snap.accounts) - 1)

    def _active_index(self, snap: AccountsSnapshot) -> int:
        return next(
            (
                i
                for i, acc in enumerate(snap.accounts)
                if acc.number == snap.active_number
            ),
            0,
        )

    def _flash_updated(self, snap: AccountsSnapshot, listview: ListView) -> None:
        """Briefly highlight rows whose stored measurement just advanced."""
        new_stamps = {acc.number: acc.usage.fetched_at for acc in snap.accounts}
        if self._stamps:
            changed = {
                num
                for num, ts in new_stamps.items()
                if ts is not None and ts != self._stamps.get(num)
            }
            for item in listview.query(AccountItem):
                if item.number in changed and not item.has_class("flash"):
                    item.add_class("flash")
                    self.set_timer(FLASH_S, partial(item.remove_class, "flash"))
        self._stamps = new_stamps

    def action_cursor_down(self) -> None:
        self.query_one("#accounts", ListView).action_cursor_down()

    def action_cursor_up(self) -> None:
        self.query_one("#accounts", ListView).action_cursor_up()

    # -- reordering ---------------------------------------------------------

    def action_toggle_order(self) -> None:
        self._set_ordering(not self._ordering)

    def _set_ordering(self, on: bool) -> None:
        """Arm or disarm reorder mode.

        Armed, ``-``/``+`` are live and Enter is not — reordering an account
        and switching to it are different intents, and one keystroke apart is
        too close for a list where Enter changes which account you are logged
        into. Arming also makes sure there is a cursor to reorder *from*: the
        watch page has none until something asks for one.
        """
        self._ordering = on
        listview = self.query_one("#accounts", ListView)
        if on:
            if listview.index is None:
                snap = self.app.snapshot
                if snap is not None and snap.accounts:
                    listview.index = self._active_index(snap)
            listview.focus()
        self._render_title()
        self.refresh_bindings()

    def _render_title(self) -> None:
        """Re-render ``#list-title`` for the current mode (subclass hook)."""

    def check_action(self, action: str, parameters: tuple) -> bool | None:
        if action == "move":
            return self._ordering  # hidden and inert until `o` arms it
        if action == "select_highlighted" and self._ordering:
            return False  # reorder mode: Enter must not switch accounts
        if action in _ACCOUNT_EDITS and self._ordering:
            return False  # reorder mode: -/+ only, one meaning for the cursor
        return True

    # -- per-account edits (`d`, `a`) -----------------------------------------

    def _highlighted_number(self) -> str | None:
        """The account under the cursor, or None when there is no cursor."""
        item = self.query_one("#accounts", ListView).highlighted_child
        return item.number if isinstance(item, AccountItem) else None

    def action_toggle_disabled_highlighted(self) -> None:
        """Hold the highlighted account out of auto-rotation, or return it.

        No confirmation: it is undone by the same key, and it never switches
        the active login — the notification says which way it went.
        """
        number = self._highlighted_number()
        if number is not None:
            self.app.do_toggle_disabled(number)

    def action_edit_identity_highlighted(self) -> None:
        number = self._highlighted_number()
        if number is not None:
            self.app.edit_identity(number)

    def action_move(self, delta: int) -> None:
        """Move the selected account ``delta`` places down the list (-1 = up).

        The list is in slot-number order, so a move is a swap of two *slots* —
        and that is how it is expressed: row *i* always holds
        ``self._numbers[i]``, because trading two accounts' numbers never
        changes which numbers exist. Passing numbers rather than "whichever
        account the last snapshot put on this row" keeps a second keypress
        correct while the refresh behind the first one is still in flight.

        The cursor moves with the account straight away — a swap takes a file
        lock, and waiting for it would make the key feel dead — and
        :meth:`_reorder_done` puts it back if the swap turns out to fail.
        """
        listview = self.query_one("#accounts", ListView)
        index = listview.index
        if index is None or not 0 <= index < len(self._numbers):
            return  # no cursor (monitor mode) or an empty list
        target = index + delta
        if not 0 <= target < len(self._numbers):
            edge = "first" if delta < 0 else "last"
            self.app.notify(f"Already {edge} in the list", timeout=2)
            return
        started = self.app.do_reorder(
            self._numbers[index],
            self._numbers[target],
            then=partial(self._reorder_done, index, target, tuple(self._numbers)),
        )
        if started:
            listview.index = target

    def _reorder_done(
        self, source: int, target: int, numbers: tuple[str, ...], ok: bool
    ) -> None:
        """Undo :meth:`action_move`'s optimistic cursor move if the swap failed.

        Only when the view still looks exactly as it was left: the list is
        still there, the same slots are in it, and the cursor has not been
        moved since. A swap can fail slowly (a live session-mode claude on the
        slot, an unreadable keychain), and by then the user may have arrowed
        elsewhere, rebuilt the list, or left the screen — yanking the cursor
        then would be worse than the stale highlight this repairs.

        The list is looked up by query rather than by ``is_mounted``: a popped
        screen still reports itself mounted after its children are gone, so
        the flag is not the question worth asking here.
        """
        if ok:
            return
        rows = self.query("#accounts")
        if not rows:
            return
        listview = rows.first(ListView)
        if listview.index == target and tuple(self._numbers) == numbers:
            listview.index = source


class SwitchScreen(AccountListScreen):
    """All accounts, full-size and alive: arrows pick, Enter switches."""

    BINDINGS = [
        # priority: outranks the focused ListView's own (hidden) enter binding
        # so "Switch" is visible in the footer; the action delegates right back
        # to the list cursor, so behavior is identical.
        Binding("enter", "select_highlighted", "Switch", priority=True),
        Binding("b", "app.switch_best", "Best pick"),
        Binding("d", "toggle_disabled_highlighted", "Disable/enable"),
        Binding("a", "edit_identity_highlighted", "Alias & name"),
        Binding("o", "toggle_order", "Reorder"),
        Binding("minus", "move(-1)", "Move up"),
        Binding("plus", "move(1)", "Move down"),
        Binding("escape,q,s", "back", "Back"),
        Binding("j", "cursor_down", show=False),
        Binding("k", "cursor_up", show=False),
    ]

    _PICK_TITLE = "switch to which account?"

    def _render_title(self) -> None:
        title = self._ORDER_TITLE if self._ordering else self._PICK_TITLE
        self.query_one("#list-title", Static).update(title)

    def on_mount(self) -> None:
        self._render_title()
        self.query_one("#accounts", ListView).focus()
        super().on_mount()

    def on_list_view_selected(self, event: ListView.Selected) -> None:
        if self._ordering:
            # `check_action` disables *this screen's* enter binding in reorder
            # mode, but the focused ListView keeps its own hidden enter
            # binding, and Textual falls through to it — which posts Selected
            # all the same. The gate has to be here too, not only on the
            # binding. (The watch screen's `_selecting` check does the same
            # job for the same reason.)
            return
        item = event.item
        if isinstance(item, AccountItem):
            self.app.do_switch(item.number)
            self.app.pop_screen()

    def on_account_item_activated(self, event: AccountItem.Activated) -> None:
        """Double click — same outcome as Enter on that row."""
        self.app.do_switch(event.item.number)
        self.app.pop_screen()

    def action_select_highlighted(self) -> None:
        listview = self.query_one("#accounts", ListView)
        if listview.display:
            listview.action_select_cursor()

    def action_back(self) -> None:
        if self._ordering:
            self._set_ordering(False)  # leave the mode before the screen
        else:
            self.app.pop_screen()


class WatchScreen(AccountListScreen):
    """Live monitor of every account, full detail, hands-off by default.

    Two modes can be armed, never both: ``s`` for switching (cursor appears
    on the active account, Enter switches and stays here — you keep watching
    on the new account) and ``o`` for reordering (``-``/``+`` move the
    selected account, Enter inert). Esc disarms whichever is on, then leaves
    the screen.

    A double click switches without arming anything, in any mode: it is a
    deliberate gesture in a way Enter is not, which is the whole reason Enter
    is gated. Either way the screen returns to hands-off monitoring after.

    ``d`` (disable / enable) and ``a`` (alias & name) are in the footer from
    the start, so the monitor says they exist. Pressed while just watching,
    either one only *arms* selection — cursor on the active account, the
    title naming the action — and acts on nothing: a row a single click
    happened to highlight is never the target of a key the user has not yet
    aimed. Once armed, the same key or Enter acts on the highlighted account.
    That is the selection's *intent*: ``s`` arms it for switching, ``d`` for
    disable / enable, ``a`` for alias & name, and Enter does what the intent
    says (the footer labels it accordingly). Whatever the intent, ``d`` and
    ``a`` act on the highlighted account. Only a switch returns to
    monitoring; a toggle or an edit leaves selection armed, since editing
    one account is often the first of several. Esc disarms.
    """

    _WATCH_TITLE = "watching all accounts"
    _SELECT_TITLES = {
        "switch": (
            "switch to which account? · enter switch · d disable/enable"
            " · a alias & name · esc cancel"
        ),
        "disable": "disable / enable which account? · d or enter toggle · esc cancel",
        "identity": "alias & name for which account? · a or enter edit · esc cancel",
    }

    BINDINGS = [
        Binding("s", "toggle_select", "Select"),
        Binding("d", "toggle_disabled_highlighted", "Disable/enable"),
        Binding("a", "edit_identity_highlighted", "Alias & name"),
        Binding("o", "toggle_order", "Reorder"),
        # One Enter per intent. `check_action` leaves exactly one of them live,
        # so the footer names what Enter will do and the key runs only that
        # (Textual tries a key's bindings in order and skips disabled ones).
        Binding("enter", "select_highlighted", "Switch", priority=True),
        Binding("enter", "enter_toggle_disabled", "Toggle", priority=True),
        Binding("enter", "enter_edit_identity", "Edit", priority=True),
        Binding("minus", "move(-1)", "Move up"),
        Binding("plus", "move(1)", "Move down"),
        Binding("f", "app.refresh_full", "Refresh", show=False),
        Binding("escape,q", "back", "Back"),
        Binding("down,j", "nav_down", show=False),
        Binding("up,k", "nav_up", show=False),
    ]

    def __init__(self) -> None:
        super().__init__()
        self._selecting = False
        self._intent = "switch"  # what Enter does while selection is armed

    def on_mount(self) -> None:
        self.watch(self.app, "refresh_status", self._on_refresh_status)
        self._render_title()
        super().on_mount()

    def _title_text(self) -> str:
        if self._selecting:
            return self._SELECT_TITLES[self._intent]
        if self._ordering:
            return self._ORDER_TITLE
        status = self.app.refresh_status
        return f"{self._WATCH_TITLE} · {status}" if status else self._WATCH_TITLE

    def _render_title(self) -> None:
        self.query_one("#list-title", Static).update(self._title_text())

    def _on_refresh_status(self, status: str) -> None:
        if not (self._selecting or self._ordering):
            self._render_title()

    def check_action(self, action: str, parameters: tuple) -> bool | None:
        enter_intent = _ENTER_INTENTS.get(action)
        if enter_intent is not None:
            # Enter is inert until selection is armed, and then means only
            # what the selection was armed for.
            if not self._selecting or self._intent != enter_intent:
                return False
        # d/a stay live in monitor mode (their first press arms selection);
        # the base class still turns them off while reordering.
        return super().check_action(action, parameters)

    def _index_after_build(
        self, snap: AccountsSnapshot, first_build: bool, previous: int | None
    ) -> int | None:
        if not (self._selecting or self._ordering):
            return None  # monitor mode: no cursor at all
        return super()._index_after_build(snap, first_build, previous)

    def _set_ordering(self, on: bool) -> None:
        """Reorder mode replaces selection: one cursor, one meaning for it."""
        if on:
            self._selecting = False
            self._intent = "switch"
        super()._set_ordering(on)
        if not on:
            self._to_monitor()

    def _set_selecting(self, on: bool, intent: str = "switch") -> None:
        self._selecting = on
        self._intent = intent if on else "switch"
        if on:
            self._ordering = False
            listview = self.query_one("#accounts", ListView)
            snap = self.app.snapshot
            if snap is not None and snap.accounts:
                listview.index = self._active_index(snap)
            listview.focus()
            self._render_title()
        else:
            self._to_monitor()
        self.refresh_bindings()

    def _to_monitor(self) -> None:
        """Back to hands-off: no cursor, no focus, the watch title again."""
        self.query_one("#accounts", ListView).index = None
        self.set_focus(None)
        self._render_title()

    def action_toggle_select(self) -> None:
        """``s`` arms selection for switching, or disarms it. Armed for
        another intent, it re-aims at switching and keeps the cursor where it
        is — the user is already pointing at the account they mean."""
        if self._selecting and self._intent != "switch":
            self._intent = "switch"
            self._render_title()
            self.refresh_bindings()
            return
        self._set_selecting(not self._selecting)

    def _arm(self, intent: str) -> bool:
        """Arm selection for ``intent`` if it is not armed yet; True if this
        press did the arming, so it must not also act."""
        if self._selecting:
            return False
        self._set_selecting(True, intent)
        return True

    def action_toggle_disabled_highlighted(self) -> None:
        if not self._arm("disable"):
            super().action_toggle_disabled_highlighted()

    def action_edit_identity_highlighted(self) -> None:
        if not self._arm("identity"):
            super().action_edit_identity_highlighted()

    def action_enter_toggle_disabled(self) -> None:
        super().action_toggle_disabled_highlighted()

    def action_enter_edit_identity(self) -> None:
        super().action_edit_identity_highlighted()

    def on_list_view_selected(self, event: ListView.Selected) -> None:
        """The ListView's own Enter. The screen's priority Enter bindings
        normally get there first; this is the path when they do not, so it
        follows the same intent rather than assuming a switch."""
        if not self._selecting:
            return  # Enter is inert until selection is armed
        item = event.item
        if not isinstance(item, AccountItem):
            return
        if self._intent == "disable":
            self.app.do_toggle_disabled(item.number)
        elif self._intent == "identity":
            self.app.edit_identity(item.number)
        else:
            self.app.do_switch(item.number)
            self._set_selecting(False)  # stay here, keep watching

    def on_account_item_activated(self, event: AccountItem.Activated) -> None:
        """Double click switches whether or not selection is armed.

        Then back to hands-off: ``_set_selecting(False)`` also clears the
        highlight the click itself put there, so the monitor is left as it
        was found.
        """
        self.app.do_switch(event.item.number)
        self._set_selecting(False)

    def action_select_highlighted(self) -> None:
        if self._selecting and self._intent == "switch":
            self.query_one("#accounts", ListView).action_select_cursor()

    def action_back(self) -> None:
        if self._selecting:
            self._set_selecting(False)
        elif self._ordering:
            self._set_ordering(False)
        else:
            self.app.pop_screen()

    def action_nav_down(self) -> None:
        listview = self.query_one("#accounts", ListView)
        if self._selecting or self._ordering:
            listview.action_cursor_down()
        else:
            listview.scroll_down(animate=False)

    def action_nav_up(self) -> None:
        listview = self.query_one("#accounts", ListView)
        if self._selecting or self._ordering:
            listview.action_cursor_up()
        else:
            listview.scroll_up(animate=False)
