# Signing in

`cswap login` adds an account, and `cswap login N` signs a stored one in again. Both run Claude Code's own sign-in in a scratch profile, so the login you are using is not touched until the new one is stored.

| Command | Who opens the link | How the sign-in comes back |
|---|---|---|
| `cswap login N` | you, in a window of your choice | you paste the code the page shows |
| `cswap login N --browser` | Claude Code, in the default browser | by itself; the account is whichever that browser holds |
| `cswap login N --private` | cswap, in a private window (Windows) | by itself |

Whichever you use, a sign-in that comes back as another account is not stored.

## In a private window

`--private` uses Chrome, Edge or Firefox, the first one installed. The address of the account is filled in. The steps on the page are:

1. Choose **Continue with email**.
2. Open the link from the mail in the same private window. It shows a six-digit code.
3. Enter the code in the first tab.
4. Choose **Authorize**.

Close other private windows first: all of them share one session, and one that is signed in to claude.ai uses that account without asking. That includes the window of an earlier `--private` sign-in.

If the window does not open, the printed link and the code still work.

## Letting cswap finish it

cswap can do steps 2 to 4, and close the window afterwards, when it can read the mailbox the mail arrives in. That works for an Outlook mailbox in Microsoft 365, through Microsoft Graph:

```bash
cswap mail connect --client-id APP_ID --tenant TENANT_ID   # once
cswap login 2 --private
```

Step 1 stays yours: that is where the page checks for automated browsers. cswap does not try to pass that check, and it stops at any other one.

While `cswap login N --private` waits, it checks the inbox every 3 seconds, for up to 15 minutes, and opens a new sign-in link in the private window. It opens only `https://claude.ai/magic-link` links in mail from `mail.anthropic.com` that is addressed to the account you are signing in and arrived after the command started. One connected mailbox serves every account whose address delivers to it, aliases included. Mail that a rule moves out of the inbox is not seen. The link is never printed or logged.

It then reads the code, enters it and approves the access, through Windows UI Automation, the interface screen readers use. Leave the window alone for those few seconds. It approves only the page that asks for Claude Code and names the address of the account you are signing in. When it does not recognise a page, it says what is left and leaves the rest to you. It knows the English page only, and Chrome and Edge only.

Once the sign-in is complete it closes the two tabs it used, and the window with them. Other tabs you have open in that window stay, and then the window stays signed in to claude.ai; cswap says so.

It needs an account with a known address: `cswap login N`, or `cswap login --email ADDRESS`. It is not used with `--sso`. If the mailbox cannot be read, cswap says so and the sign-in goes on; open the link from the mail yourself.

## Connecting the mailbox

`cswap mail connect` opens Microsoft's sign-in in your default browser and asks for one permission, `Mail.Read`: read the mail of the person who signs in. It cannot send, change or delete mail, or read anyone else's.

| Command | |
|---|---|
| `cswap mail connect --client-id ID [--tenant ID]` | sign in with your app registration |
| `cswap mail connect` | sign in again with the same one |
| `cswap mail` | show which mailbox is connected |
| `cswap mail disconnect` | delete the stored access |

The access is kept in `mailbox.json` in the [backup directory](../README.md#data-locations), encrypted for your Windows user; `cswap export` leaves it out. It lasts until it goes unused for 90 days or your organisation revokes it. `cswap mail disconnect` deletes the copy on this computer. To withdraw the consent itself, remove the app under [My Apps](https://myapps.microsoft.com).

### The app registration

Microsoft gives access to a registered app, and cswap has none of its own, so you or your administrator register one in the [Entra admin center](https://entra.microsoft.com) under **App registrations**:

1. **New registration**, for accounts in your organisation only.
2. Under **Redirect URI** choose **Public client/native (mobile & desktop)** and enter `http://localhost`.
3. Under **API permissions** add the Microsoft Graph delegated permission `Mail.Read`.
4. Pass the **Application (client) ID** as `--client-id` and the **Directory (tenant) ID** as `--tenant`.

It needs no secret. Many organisations let only an administrator consent to `Mail.Read`; Microsoft's page then says so.
