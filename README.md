# Omarchy FTP Client

A two-pane FTP/FTPS client for the Omarchy shell. Your local files are on the left and
the remote server files are on the right. Browse folders and manage files using the
keyboard or the mouse.

The client opens as a fullscreen overlay with a centred panel. Press `Esc` or click
outside the panel to hide it.

## Screenshots

<p align="center">
  <img src="screenshots/login.png" width="48%" alt="FTP Client login screen">
  <img src="screenshots/panel.png" width="48%" alt="FTP Client file manager panel">
</p>

## Features

- Connect using **FTPS** with certificate verification, **FTPS, any certificate** for
  encrypted connections to servers with untrusted or self-signed certificates, or
  **Plain FTP**.
- Browse local and remote folders side by side, including hidden files.
- Copy and move files and folders recursively between the two panes, with transfer
  progress and cancellation.
- Create folders, rename items, and permanently delete files and folders.
- Confirm before overwriting existing items.
- Keep a history of recent connections without saving passwords.
- Continue browsing and transferring files while the overlay is hidden.

## Requirements

- Omarchy with third-party shell plugin support.
- `python3` (the helper uses only the Python standard library; no additional Python
  packages are required).
- Optional: `hyprctl` to display the Delete key name for the active keyboard layout;
  `notify-send` to receive desktop notifications while the overlay is hidden.

## Installation

Install and enable the plugin with:

```sh
omarchy plugin add https://github.com/bonnyatole/omarchy-ftp.git --enable
```

Omarchy asks you to confirm before installing a third-party plugin. Plugins run
unsandboxed with your user account's permissions, so only install this plugin if you
trust its source.

To update the plugin:

```sh
omarchy plugin update io.github.bonnyatole.omarchy-ftp
```

To remove it:

```sh
omarchy plugin remove io.github.bonnyatole.omarchy-ftp
```

## Usage

### Open the client

Run:

```sh
omarchy-shell shell toggle io.github.bonnyatole.omarchy-ftp
```

You can also add a keyboard shortcut to your Hyprland configuration, for example in
`~/.config/hypr/bindings.lua`:

```lua
o.bind("SUPER + CTRL + SHIFT + F", "FTP client", { panel = "io.github.bonnyatole.omarchy-ftp" })
```

The command accepts an optional JSON payload to pre-fill the connection form:

```sh
omarchy-shell shell toggle io.github.bonnyatole.omarchy-ftp '{"host":"192.168.1.10","port":21,"user":"me","security":"plain"}'
```

Supported fields are `host`, `port`, `user`, and `security` (`ftps`, `ftps-insecure`,
or `plain`). A password is never accepted from the payload.

### Connect to a server

Enter the server host, port, username, and password. The default port is `21`.
Choose one of the following security modes:

- **FTPS**: explicit FTPS (`AUTH TLS`) with certificate and hostname verification.
- **FTPS, any certificate**: encrypts the connection but does not verify the server's
  certificate or identity. Use it only when you trust the server and understand the
  risk.
- **Plain FTP**: sends credentials and file contents without encryption. Use it only
  on a network you trust.

The client remembers the host, port, username, and security mode of up to 20 recent
connections. It never saves the password. The most recent connection is pre-filled
when you open the client again; use the arrow in the Host field to browse the history.
Select an entry with `Enter`; remove an entry with `Delete` or its `x` button.

### Browse and manage files

The local pane is on the left and the remote pane is on the right. Select one or more
items, then use the toolbar or keyboard shortcuts to act on them. `Copy` and `Move`
always transfer the selection to the folder currently open in the other pane; they do
not use a clipboard or a separate Paste action.

- **Copy** transfers the selected items and leaves the originals in place.
- **Move** transfers the selected items first, then deletes the originals only if the
  transfer completed without skipped items.
- **Rename** changes an item's name in its current folder.
- **New folder** creates a folder in the active pane.
- **Delete** permanently removes the selected items after confirmation.

Folders are transferred recursively. Existing destination items trigger an overwrite
confirmation; nothing is overwritten silently. If a recursive transfer encounters an
unsupported item or an error partway through, items already transferred may remain in
the destination. For Move, the originals are kept unless the entire transfer succeeds
and no items were skipped.

Every folder except the root has a `..` entry to go up one level. It cannot be selected,
copied, or deleted. If no items are selected, actions apply to the item under the cursor.

### Keyboard shortcuts

**Connection form**

| Key | Action |
| --- | --- |
| `Tab` / `Shift+Tab` | Move through the fields, security choices, and Connect button |
| `Left` / `Right` | Choose a security mode when a security button is focused |
| `Enter` / `Space` | Activate a security choice; `Enter` in a text field connects |
| `Down` in Host or User | Open the recent-connections list |
| `Up` / `Down` | Move through the recent-connections list |
| `Enter` | Select a recent connection |
| `Delete` | Forget the selected recent connection |
| `Esc` | Close the recent-connections list, or hide the overlay |

**File browser**

| Key | Action |
| --- | --- |
| `Tab` / `Shift+Tab` | Switch between the local and remote panes |
| `Left` / `Right` | Focus the local or remote pane |
| `Up` / `Down` / `PageUp` / `PageDown` / `Home` / `End` | Move the cursor (`Shift` extends the selection) |
| `Enter` / double-click | Open a folder; on `..`, go up one level |
| `Backspace` | Go up one level |
| `Space` | Toggle selection of the current item |
| `Ctrl+A` | Select all items in the active pane |
| `F1` or `Ctrl+C` | Copy the selection to the other pane |
| `F2` or `Ctrl+X` | Move the selection to the other pane |
| `F3` or `Ctrl+Shift+N` | Create a folder |
| `F4` | Rename the selected item |
| `F5` or `Ctrl+R` | Refresh both panes |
| `F6` or `Ctrl+H` | Show or hide hidden files |
| `F7` | Disconnect and return to the connection form |
| `F8` | Cancel the running transfer |
| `Delete` | Permanently delete the selection after confirmation |
| `Esc` | Hide the overlay without disconnecting |
| `Ctrl+Q` | Quit the client and disconnect (asks before cancelling an active transfer) |

The Delete action has no F-key and is shown separately on the right of the toolbar. Its
button displays the key name detected for the active keyboard layout through `hyprctl`,
falling back to `Del`. The displayed name is a best effort for common layouts; the
physical key label may differ on some keyboards (for example, `Canc` on Italian
keyboards or `Entf` on German ones).

**Dialogs**

Use `Tab` / `Shift+Tab` or `Left` / `Right` to change the highlighted button, then
`Enter` or `Space` to activate it. `Esc` cancels. In the Delete confirmation, Cancel is
highlighted by default.

## Background behaviour

Hiding the overlay with `Esc` or by clicking outside the panel does not disconnect the
server or stop a running transfer. Reopen the client to return to the same folders and
session.

When the overlay is hidden, the client can send desktop notifications for completed or
failed transfers, pending questions, and connection loss. Notifications require
`notify-send`.

The connection remains open until you disconnect, quit the client, or the Omarchy shell
exits. After the connection has been idle for a short period, the client checks whether the
server is still reachable and attempts to reconnect if necessary.

**Automatic close:** if the overlay remains hidden for 10 minutes with no transfer or
request in progress, the session ends automatically. The connection is closed, the
helper process stops, and the password is forgotten. The host, port, and username remain
in the form for the next time you open the client. The timer starts when the overlay is
hidden (or when a transfer finishes while it is hidden), resets when you show the
client, and does not run while the overlay is visible.

## Security and data handling

- The password is sent to the helper through standard input, not as a command-line
  argument. It is kept in memory only and is never written to the connection history.
- Connection history is stored in
  `~/.local/state/omarchy-ftp/connections.json` with restrictive file permissions. The
  location follows `$XDG_STATE_HOME` when that variable is set.
- Plain FTP is unencrypted. FTPS with **any certificate** encrypts traffic but does not
  authenticate the server's identity. Prefer verified FTPS whenever possible.
- Server-provided names and messages are displayed as plain text. Names are validated
  before being used as paths.
- Symbolic links are not followed during transfers. Remote symbolic links and special
  files are skipped; local symbolic links and special files are also skipped when
  uploading. Deleting a symbolic link removes the link itself, not its target.
- Downloads are written to a uniquely named temporary file in the destination folder
  and renamed into place when complete. Uploads use a temporary file on the server and
  publish it only after the transfer completes. Existing destination files are kept if
  a transfer is cancelled before publishing.
- A file cannot replace a folder, and a folder cannot replace a file. A conflict inside
  a recursively transferred folder may be discovered after other items have already
  transferred; those completed items are not automatically rolled back.
- Recursive transfers and deletions have depth and entry-count limits.
- Delete is permanent; there is no trash or undo. If a large deletion is interrupted,
  some earlier items may already have been removed.

## Limitations

- Only explicit FTPS (`AUTH TLS`) is supported. Implicit FTPS and SFTP (SSH) are not
  supported.
- FTP does not provide a server-side copy operation. Copy and Move always transfer
  between the local and remote panes; use Rename to change a name within a pane.
- Only one transfer runs at a time.
- Cancelling a transfer removes its in-progress temporary file, but files completed
  earlier in the same operation remain in the destination. If the connection or process
  is interrupted unexpectedly, a temporary `.part` file (or, in rare recovery cases, a
  `.bak` file) may remain and can be removed manually.
- Servers without `MLSD` are handled using `LIST` where possible. In this fallback
  mode, modification dates may be unavailable.
- The connection history is the only saved connection list; there are no named
  bookmarks.

## License

MIT
