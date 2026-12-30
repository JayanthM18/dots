# Midnight GNOME

My macOS-inspired GNOME desktop on CachyOS. It has dark glass menus, a dock that gets out of the way when I maximize a window, and a terminal prompt that shows where I am.

- **GNOME** — centered calendar, live backdrop blur on Quick Settings and notification banners, and right-side traffic-light window controls.
- **GNOME Console** — a Midnight Slate color palette with IBM Plex Mono.
- **Fish** — current directory, Git branch or detached commit, and a red prompt arrow when a command fails.
- **Firefox** — circular window buttons matching GTK apps.

## Screenshots

![Midnight GNOME setup CLI with Install, Restore, Status, Update, and Download apps in the main menu](docs/screenshots/setup-cli.png)

## Setup

After cloning, open a terminal and run this from the repo root. The installer needs Python 3.10 or newer.

```sh
/usr/bin/python3 setup.py --install-deps
```

Choose **Install**, **Restore**, **Status**, **Update**, or **Download apps** on the first screen. Use **↑ / ↓** to move and **Enter** to confirm. On the component screen, **Space** toggles the highlighted item. All available components start checked. Review your choices before applying them. Press **B** or **←** to go back one screen and **Esc** or **q** to cancel. The keyboard menu uses Python’s standard `curses` module.

After you choose **Install**, the terminal shows each step as it starts. The summary lists what changed, what was reused or skipped, and where backups were saved. If a step fails, setup reports where it stopped and which earlier changes went through.

## Download apps

Choose **Download apps** from the main menu to install software on its own. Use **↑ / ↓** to move and **Space** to check the apps you want. Everything starts unchecked. Press **Enter** to review the list, then choose **Download and install** or go back to edit your selection.

![Download apps checklist with GitHub CLI, fzf, jq, and Bruno selected](docs/screenshots/download-apps.png)

To install apps alongside a desktop profile, use **Choose apps** on the **Review installation** screen.

- **Distro packages** cover Neovim, LibreOffice, ripgrep, VLC, GitHub CLI, fzf, and jq through `pacman`, `apt-get`, or `dnf`.
- **Flathub** provides VSCodium, Discord, Pika Backup, Bitwarden, LocalSend, PDF Arranger, Planify, Extension Manager, and Bruno as per-user installs.

Setup installs Flatpak if needed and adds the user-level Flathub remote. Native packages may prompt for `sudo`. Apps stay installed after a dotfiles restore.

The script installs compatible releases of [User Themes](https://extensions.gnome.org/extension/19/user-themes/), [Dash to Dock](https://extensions.gnome.org/extension/307/dash-to-dock/), [Blur my Shell](https://extensions.gnome.org/extension/3193/blur-my-shell/), and [Just Perfection](https://extensions.gnome.org/extension/3843/just-perfection/) from the GNOME extension catalog. It applies the appearance settings, sets Fish as the shell in Console, and assigns **Super+Q** if the shortcut is free. It backs up replaced files and previous settings under `~/.local/state/midnight-gnome/` or your XDG state directory.

Sign out and back in to load new extensions. If Firefox has no profile yet, open it once and rerun setup, then restart Firefox.

Run setup without `--install-deps` if the dependencies are already installed. That flag uses `sudo` only for missing packages on Arch-based, Fedora, or Debian-based distros. On other distros, install dconf, GLib's schema compiler, PyGObject, Fish, GNOME Console, and IBM Plex Mono through your package manager.

The reference setup uses GNOME Shell 51 and GNOME Console 51 on CachyOS. Extension compatibility and the look can vary by GNOME version. Older Console releases without custom palettes still get the desktop and Fish setup.

Choose your wallpaper in GNOME Settings. Wallpaper files and system login or boot configuration are kept outside this repo.

## Restore a backup

Choose **Restore** on the first screen, or open the backup picker directly:

```sh
/usr/bin/python3 setup.py --restore
```

Pick an installation by profile and date, then review and confirm **Restore backup**. New backups track the files, GNOME extensions, and settings setup changed. Restore removes items created by that installation and keeps changes you made afterward. System packages installed with `--install-deps` stay installed.

Older backups can restore their saved files and settings. They cannot remove items setup created or detect newer edits, so review an older backup before applying it.

## Check what's installed

Open **Status** from the first screen or run `python3 setup.py --status` for plain text. Status shows your desktop session, checks the files for each desktop profile in this checkout, and lists Fish and Firefox separately because they can be installed with any profile that includes them. Highlight a row to see its details.

Status compares the current files with this checkout, so edits, partial installs, and restores can change what it reports. It also checks the selected GNOME Shell theme and whether Firefox's custom CSS setting is enabled. Opening Status makes no changes.

## Update installed dotfiles

After pulling your latest changes, run `python3 setup.py` and choose **Update**. Pick a detected profile and review the components before applying the update. **shared** updates only the detected Fish and Firefox components and works from any desktop session.

The review lists each file to create or replace and each GNOME setting that will change. Highlight an entry and press **Enter** to see its full path and, for settings, its current and new values. Choose **Apply update** at the bottom. If the checkout or your settings change while you review, reopen Update to see the new plan.

Update uses the files in your checkout. It can add new files within an installed component and backs up files and settings it replaces. Use **Restore** to undo the update. Detection uses known config files and, for custom desktop profiles, saved installation fingerprints. If every matching file for a custom profile has been edited or removed, use **Install** to select it explicitly.

## Run without the menu

```sh
/usr/bin/python3 setup.py --list
/usr/bin/python3 setup.py --profile gnome --skip firefox --install-deps
/usr/bin/python3 setup.py --profile shared --only fish --install-deps
/usr/bin/python3 setup.py --non-interactive --install-deps
```

The default is `gnome` in GNOME and `shared` elsewhere. Shared installs never apply GNOME settings. Use `--only desktop` when you want a profile’s desktop configuration by itself. Repeat `--skip` or `--only` to specify multiple components. To open the component menu for a specific profile, use `--interactive --profile NAME`.

## Add a desktop or window manager

Put the new config in the same repository. For example, create `profiles/plasma/profile.json` with:

```json
{
  "description": "My KDE Plasma configuration",
  "sessions": ["KDE"],
  "include": ["fish", "firefox"]
}
```

- Put files destined for `~/.config` under `profiles/plasma/config/`. For example, `profiles/plasma/config/kdeglobals` maps to `~/.config/kdeglobals`.
- Put files destined for `~/.local/share` under `profiles/plasma/data/`. The installer respects both XDG directory overrides.
- Set `include` to the shared components you want, or omit it for a desktop-only profile. Set `sessions` to the values your desktop uses in `XDG_CURRENT_DESKTOP`, or omit it if you want the files installable from any session.

After adding your files, run `/usr/bin/python3 setup.py --profile plasma` from Plasma. Custom profiles install files and back up any they replace. Install the desktop, themes, or plugins those files depend on through their usual package sources.
