#!/usr/bin/env python3
"""Install, update, inspect, or restore desktop dotfiles for the current user."""
import argparse
import configparser
from dataclasses import dataclass
from hashlib import sha256
import importlib.util
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import urllib.parse
import urllib.request
import zipfile

from installer_profiles import (
    BACK, COMPONENT_DETAILS, choose_app_install, choose_install, default_profile, desktop_available, discover,
    profile_files, select,
    terminal_menu,
)
from installer_backup import (
    Backup, choose_backup, fingerprint, installed_profile_names, list_backups, restore_backup,
)
from installer_apps import PACKAGE_MANAGERS, install_apps
from installer_progress import InstallProgress

ROOT = Path(__file__).resolve().parent
CATALOG = "https://extensions.gnome.org"
EXTENSIONS = {
    "user-theme@gnome-shell-extensions.gcampax.github.com": "User Themes",
    "dash-to-dock@micxgx.gmail.com": "Dash to Dock",
    "blur-my-shell@aunetx": "Blur my Shell",
    "just-perfection-desktop@just-perfection": "Just Perfection",
}
OTHER_DOCKS = {"ubuntu-dock@ubuntu.com", "dash2dock-lite@icedman.github.com",
               "dash-to-panel@jderose9.github.com"}
KEYBINDINGS = "org.gnome.settings-daemon.plugins.media-keys"
TERMINAL_PATH = "/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/midnight-terminal/"
FIREFOX_PREF = b'user_pref("toolkit.legacyUserProfileCustomizations.stylesheets", true);'
FIREFOX_PREF_PATTERN = re.compile(
    rb'^\s*user_pref\(\s*"toolkit\.legacyUserProfileCustomizations\.stylesheets"\s*,\s*(true|false)\s*\);',
    re.M,
)
FIREFOX_CSS = Path("chrome/userChrome.css")
FIREFOX_BEGIN = b"/* Midnight GNOME start */"
FIREFOX_END = b"/* Midnight GNOME end */"
# Standalone userChrome.css from the original desktop customization.
FIREFOX_LEGACY_DIGEST = "7e50b38d3a71df1f4e3e047be4b6404726788ddf26437c8799e82986d8bf23bf"
FISH_PROMPT = Path("fish/functions/fish_prompt.fish")
FISH_SIGNATURE = b"function fish_prompt --description 'Current folder and Git branch'"
GTK_STYLES = (Path("gtk-3.0/gtk.css"), Path("gtk-4.0/gtk.css"))
SHELL_THEME = Path("themes/GNOME-Center-Glass/gnome-shell/gnome-shell.css")


def run(*args):
    return subprocess.check_output(args, text=True).strip()


def backup_state():
    home = Path.home()
    return Path(os.environ.get("XDG_STATE_HOME", home / ".local/state")) / "midnight-gnome"


def install_dependencies(install, gnome, fish, report):
    missing = {}
    if gnome and not importlib.util.find_spec("gi"):
        missing["PyGObject"] = ("python-gobject", "python3-gobject", "python3-gi")
    required = {
        "dconf": ("dconf", "dconf", "dconf-cli"),
        "glib-compile-schemas": ("glib2", "glib2", "libglib2.0-bin"),
        "kgx": ("gnome-console", "gnome-console", "gnome-console"),
    } if gnome else {}
    if fish:
        required["fish"] = ("fish", "fish", "fish")
    for command, packages in required.items():
        if not shutil.which(command):
            missing[command] = packages
    if gnome and (not shutil.which("fc-list") or "IBM Plex Mono" not in run("fc-list", ":", "family")):
        missing["IBM Plex Mono"] = ("ttf-ibm-plex", "ibm-plex-mono-fonts", "fonts-ibm-plex")
    if not missing:
        return []
    for index, manager in enumerate(PACKAGE_MANAGERS):
        if shutil.which(manager[0]):
            packages = list(dict.fromkeys(versions[index] for versions in missing.values()))
            command = ["sudo", *manager, *packages]
            if install:
                report("Installing packages: " + ", ".join(packages))
                subprocess.run(command, check=True)
                return packages
            raise ValueError("Missing dependencies. Rerun with --install-deps or run:\n  " + " ".join(command))
    raise ValueError("Install these dependencies with your distro's package manager: " + ", ".join(missing))


def fetch(url, limit):
    with urllib.request.urlopen(url, timeout=25) as response:
        final = urllib.parse.urlsplit(response.geturl())
        if final.scheme != "https" or final.netloc not in (
            "extensions.gnome.org", "cdn.extensions.gnome.org"
        ):
            raise ValueError("Unexpected redirect from the GNOME extension catalog.")
        data = response.read(limit + 1)
        if len(data) > limit:
            raise ValueError("The GNOME extension download exceeded its size limit.")
        return data


def supports(metadata, uuid, major):
    return metadata.get("uuid") == uuid and any(
        version.split(".")[0] == major for version in metadata.get("shell-version", [])
    )


def stage_extension(uuid, major, stage):
    info = json.loads(fetch(CATALOG + "/extension-info/?" + urllib.parse.urlencode(
        {"uuid": uuid, "shell_version": major}), 2_000_000))
    url = urllib.parse.urljoin(CATALOG, info.get("download_url") or "")
    parsed = urllib.parse.urlsplit(url)
    if (parsed.scheme, parsed.netloc, urllib.parse.unquote(parsed.path)) != (
        "https", "extensions.gnome.org", f"/download-extension/{uuid}.shell-extension.zip"
    ):
        raise ValueError(f"GNOME Extensions has no download for {uuid} on GNOME {major}.")
    with zipfile.ZipFile(io.BytesIO(fetch(url, 25_000_000))) as archive:
        files = archive.infolist()
        if sum(item.file_size for item in files) > 75_000_000:
            raise ValueError(f"Extension archive is unexpectedly large: {uuid}")
        for item in files:
            name = PurePosixPath(item.filename)
            if (name.is_absolute() or ".." in name.parts or "\\" in item.filename or
                    stat.S_ISLNK(item.external_attr >> 16)):
                raise ValueError(f"Unsafe path in the extension archive: {item.filename}")
        metadata = json.loads(archive.read("metadata.json"))
        if not supports(metadata, uuid, major) or "extension.js" not in archive.namelist():
            raise ValueError(f"Extension metadata does not match {uuid} on GNOME {major}.")
        archive.extractall(stage)
    schemas = stage / "schemas"
    if schemas.is_dir() and any(schemas.glob("*.gschema.xml")):
        subprocess.run(["glib-compile-schemas", "--strict", str(schemas)], check=True)


def prepare_extensions(major, user_data, staging, progress=None):
    system_data = os.environ.get("XDG_DATA_DIRS", "/usr/local/share:/usr/share")
    search = [user_data, *(Path(path) for path in system_data.split(":") if path)]
    installs = {}
    for uuid, name in EXTENSIONS.items():
        extension = Path("gnome-shell/extensions") / uuid
        existing = next((data / extension for data in search if (data / extension).exists()), None)
        if existing:
            metadata = existing / "metadata.json"
            if metadata.is_file() and supports(json.loads(metadata.read_text()), uuid, major):
                if progress:
                    progress.detail(f"{name} is already available.")
                    progress.record("Reused", name, "compatible GNOME extension")
                continue
            if existing == user_data / extension:
                raise ValueError(f"Update or move the incompatible user extension at {existing}, then rerun setup.")
        stage = staging / uuid
        if progress:
            progress.detail(f"Downloading and checking {name} for GNOME {major}.")
        stage_extension(uuid, major, stage)
        installs[user_data / extension] = stage
    return installs


def install_extension(destination, stage, saved):
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent) as temp:
        prepared = Path(temp) / destination.name
        shutil.copytree(stage, prepared)
        saved.record_path(destination, prepared, extension=True)
        prepared.rename(destination)


def put_file(destination, data, saved):
    if destination.is_file() and destination.read_bytes() == data:
        return False
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=destination.parent, delete=False) as temporary:
        path = Path(temporary.name)
        try:
            temporary.write(data)
            temporary.flush()
            path.chmod(0o644)
            saved.record_path(destination, path)
            path.replace(destination)
        finally:
            path.unlink(missing_ok=True)
    return True


def merged_content(target, current, addition, begin, end, *, standalone_digest=None):
    start = current.find(begin)
    finish = current.find(end, start) if start >= 0 else -1
    if start >= 0 and finish < 0:
        raise ValueError(f"Unclosed Midnight GNOME block in {target}.")
    block = begin + b"\n" + addition.rstrip() + b"\n" + end
    if start >= 0:
        updated = current[:start] + block + current[finish + len(end):]
    elif standalone_digest and sha256(current.strip()).hexdigest() == standalone_digest:
        if current.strip() == addition.strip():
            return current
        updated = block + b"\n"
    elif addition in current:
        return current
    else:
        updated = current + (b"\n\n" if current else b"") + block + b"\n"
    return updated


def firefox_profile(config):
    home = Path.home()
    roots = (config / "mozilla/firefox", home / ".mozilla/firefox",
             home / ".var/app/org.mozilla.firefox/.mozilla/firefox",
             home / "snap/firefox/common/.mozilla/firefox")
    for root in roots:
        ini = configparser.ConfigParser(interpolation=None)
        ini.read(root / "profiles.ini")
        for section in ini.sections():
            if section.startswith("Install") and ini.has_option(section, "Default"):
                profile = root / ini[section]["Default"]
                if profile.is_dir():
                    return profile
        for section in ini.sections():
            if section.startswith("Profile") and ini[section].get("Default") == "1":
                profile = root / ini[section]["Path"]
                if profile.is_dir():
                    return profile
    return None


def gnome_files(config, data):
    source = ROOT / "home"
    for file in GTK_STYLES:
        gtk = (source / ".config" / file).read_bytes()
        begin, *lines, end = gtk.splitlines()
        target = config / file
        yield target, merged_content(target, read_status_file(target), b"\n".join(lines), begin, end)

    themes = source / ".local/share/themes"
    for path in themes.rglob("*"):
        if path.is_file():
            yield data / "themes" / path.relative_to(themes), path.read_bytes()


def fish_file(config):
    return config / FISH_PROMPT, (ROOT / "home/.config" / FISH_PROMPT).read_bytes()


def firefox_content(target, current):
    return merged_content(target, current, (ROOT / "firefox" / FIREFOX_CSS).read_bytes(),
                          FIREFOX_BEGIN, FIREFOX_END, standalone_digest=FIREFOX_LEGACY_DIGEST)


def install_firefox(config, saved):
    profile = firefox_profile(config)
    if profile is None:
        return None
    target = profile / FIREFOX_CSS
    changed = put_file(target, firefox_content(target, read_status_file(target)), saved)
    user_js = profile / "user.js"
    preferences = user_js.read_bytes() if user_js.is_file() else b""
    values = FIREFOX_PREF_PATTERN.findall(preferences)
    if not values or values[-1] != b"true":
        prefix = preferences.rstrip(b"\n") + b"\n" if preferences else b""
        changed = put_file(user_js, prefix + FIREFOX_PREF + b"\n", saved) or changed
    return changed


def read_status_file(path):
    return path.read_bytes() if path.is_file() else b""


def file_status(matches, present, total):
    if matches == total:
        label = "Installed"
    elif matches:
        label = "Partial or modified"
    elif present:
        label = "Different files"
    else:
        label = "Not installed"
    return label, f"{matches} of {total} files match this checkout."


def profile_status(files):
    present = sum(target.is_file() for _, target in files)
    matches = sum(target.is_file() and target.read_bytes() == source.read_bytes()
                  for source, target in files)
    return file_status(matches, present, len(files))


def gnome_status(config, data):
    themes = ROOT / "home/.local/share/themes"
    files = [path for path in themes.rglob("*") if path.is_file()]
    matches = 0
    present = 0
    for source in files:
        target = data / "themes" / source.relative_to(themes)
        present += target.is_file()
        matches += read_status_file(target) == source.read_bytes()
    for style in GTK_STYLES:
        begin, *body, end = (ROOT / "home/.config" / style).read_bytes().splitlines()
        current = read_status_file(config / style)
        present += begin in current or end in current
        matches += b"\n".join(body) in current

    label, detail = file_status(matches, present, len(files) + len(GTK_STYLES))
    if shutil.which("dconf"):
        result = subprocess.run(
            ["dconf", "read", "/org/gnome/shell/extensions/user-theme/name"],
            capture_output=True, text=True,
        )
        if result.returncode == 0:
            if result.stdout.strip() == "'GNOME-Center-Glass'":
                return label, detail + " GNOME is configured to use the Midnight shell theme."
            if label == "Installed":
                return "Files installed, theme not selected", detail
            return label, detail
    if label == "Installed":
        detail += " Shell theme selection could not be checked."
    return label, detail


def firefox_status(config):
    profile = firefox_profile(config)
    if profile is None:
        return "Not installed", "No default Firefox profile was found."
    current = read_status_file(profile / FIREFOX_CSS)
    if (ROOT / "firefox" / FIREFOX_CSS).read_bytes().rstrip() not in current:
        if FIREFOX_BEGIN in current or FIREFOX_END in current:
            return "Modified", "The Midnight style block differs from this checkout."
        return "Not installed", "The Midnight style was not found in the default Firefox profile."
    values = FIREFOX_PREF_PATTERN.findall(read_status_file(profile / "prefs.js"))
    values += FIREFOX_PREF_PATTERN.findall(read_status_file(profile / "user.js"))
    if not values or values[-1] != b"true":
        return "Files installed, CSS disabled", "The default Firefox profile has the style but custom CSS is disabled."
    return "Installed", "The default Firefox profile has the Midnight style and custom CSS is enabled."


def status_items(profiles):
    home = Path.home()
    config = Path(os.environ.get("XDG_CONFIG_HOME", home / ".config"))
    data = Path(os.environ.get("XDG_DATA_HOME", home / ".local/share"))
    checks = [("GNOME desktop", lambda: gnome_status(config, data))]
    for name, profile in profiles.items():
        if profile.directory:
            checks.append((f"{name} desktop", lambda directory=profile.directory:
                           profile_status(profile_files(directory, config, data))))
    checks.extend([
        ("Fish prompt", lambda: profile_status([(ROOT / "home/.config" / FISH_PROMPT, config / FISH_PROMPT)])),
        ("Firefox window controls", lambda: firefox_status(config)),
    ])
    items = []
    for name, check in checks:
        try:
            label, detail = check()
        except (OSError, ValueError, configparser.Error) as error:
            label, detail = "Could not check", str(error)
        items.append((f"{name}: {label}", detail))
    return items


def update_candidates(profiles, desktop):
    home = Path.home()
    config = Path(os.environ.get("XDG_CONFIG_HOME", home / ".config"))
    data = Path(os.environ.get("XDG_DATA_HOME", home / ".local/share"))
    custom = {name: profile_files(profile.directory, config, data)
              for name, profile in profiles.items()
              if profile.directory and desktop_available(profile, desktop)}
    targets = {name: {target for _, target in files} for name, files in custom.items()}
    recorded = installed_profile_names(backup_state(), targets, (config, data)) if targets else set()

    prompt = read_status_file(config / FISH_PROMPT)
    firefox = firefox_profile(config)
    css = read_status_file(firefox / FIREFOX_CSS) if firefox else b""
    present = {
        "fish": FISH_SIGNATURE in prompt or prompt == (ROOT / "home/.config" / FISH_PROMPT).read_bytes(),
        "firefox": (FIREFOX_BEGIN in css and FIREFOX_END in css
                    or (ROOT / "firefox" / FIREFOX_CSS).read_bytes().rstrip() in css
                    or sha256(css.strip()).hexdigest() == FIREFOX_LEGACY_DIGEST),
    }
    candidates = {}
    for name, profile in profiles.items():
        if "desktop" in profile.components:
            if not desktop_available(profile, desktop):
                continue
            if name == "gnome":
                has_desktop = (data / SHELL_THEME).is_file()
            else:
                has_desktop = name in recorded or all(
                    target.is_file() and target.read_bytes() == source.read_bytes()
                    for source, target in custom[name]
                )
            if not has_desktop:
                continue
        components = tuple(part for part in profile.components if part == "desktop" or present[part])
        if components:
            candidates[name] = components
    return candidates


@dataclass(frozen=True)
class UpdatePlan:
    name: str
    components: tuple
    files: tuple
    settings: tuple
    extensions: dict
    profile_paths: tuple

    def review_rows(self):
        rows = []
        for destination, stage in self.extensions.items():
            for source in sorted(stage.rglob("*")):
                if source.is_file():
                    path = destination / source.relative_to(stage)
                    rows.append((f"Create {path}", f"Create extension file\n{path}"))
        for path, before, _ in self.files:
            action = "Create" if before is None else "Replace"
            rows.append((f"{action} {path}", f"{action} file\n{path}"))
        for key, before, after in self.settings:
            rows.append((f"Set {key}", f"{key}\n\nCurrent stored value\n{before or '(unset)'}"
                         f"\n\nNew value\n{after}"))
        return rows


def build_update(name, components, profile, *, staging=None, extensions=None):
    home = Path.home()
    config = Path(os.environ.get("XDG_CONFIG_HOME", home / ".config"))
    data = Path(os.environ.get("XDG_DATA_HOME", home / ".local/share"))
    payloads = {}
    settings = {}
    profile_paths = ()
    if "desktop" in components:
        if name == "gnome":
            from gi.repository import GLib
            from gnome.apply import BLUR_UUID, plan_appearance

            if extensions is None:
                stage = Path(tempfile.mkdtemp(prefix="extensions-", dir=staging))
                extensions = prepare_extensions(gnome_major(), data, stage)
            for destination in extensions:
                if fingerprint(destination) is not None:
                    raise ValueError(f"Extension directory already exists: {destination}")
            blur = extensions.get(data / "gnome-shell/extensions" / BLUR_UUID)
            settings, _ = plan_appearance(blur / "schemas" if blur else None)
            settings.update(session_settings("fish" in components))
            settings = {key: GLib.Variant.parse(None, value, None, None).print_(True)
                        for key, value in settings.items()}
            payloads.update(gnome_files(config, data))
        else:
            payloads.update((target, source.read_bytes())
                            for source, target in profile_files(profile.directory, config, data))
            profile_paths = tuple(payloads)
    if "fish" in components:
        target, content = fish_file(config)
        payloads[target] = content
    if "firefox" in components:
        firefox = firefox_profile(config)
        if firefox is None:
            raise ValueError("The Firefox profile is no longer available. Reopen Update to review again.")
        target = firefox / FIREFOX_CSS
        current = payloads[target] if target in payloads else read_status_file(target)
        payloads[target] = firefox_content(target, current)

    files = []
    for target, content in payloads.items():
        before = fingerprint(target) if not target.is_dir() or target.is_symlink() else "directory"
        if before and not before.startswith(("file:", "link:")):
            raise ValueError(f"Cannot replace a non-file: {target}")
        if not target.is_file() or target.read_bytes() != content:
            files.append((target, before, content))
    changes = []
    if settings:
        result = subprocess.run(["dconf", "dump", "/org/gnome/"], capture_output=True, text=True, check=True)
        snapshot = configparser.ConfigParser(interpolation=None)
        snapshot.optionxform = str
        snapshot.read_string(result.stdout)
        for key, after in settings.items():
            section, option = key.removeprefix("/org/gnome/").rsplit("/", 1)
            before = snapshot.get(section, option, fallback="")
            if before != after:
                changes.append((key, before, after))
    return UpdatePlan(name, components, tuple(files), tuple(changes), extensions or {}, profile_paths)


def apply_update(plan, profile):
    current = build_update(plan.name, plan.components, profile, extensions=plan.extensions)
    if current != plan:
        raise ValueError("Files or settings changed after review. Reopen Update to review the new changes.")

    progress = InstallProgress(plan.name, updating=True)
    try:
        progress.step("Preparing backup")
        state = backup_state()
        state.mkdir(parents=True, exist_ok=True)
        backup = Path(tempfile.mkdtemp(prefix="backup-", dir=state))
        saved = Backup(backup, plan.name, plan.components)
        progress.backup = backup
        if plan.extensions:
            progress.step("Installing reviewed GNOME extensions")
            for destination, stage in plan.extensions.items():
                install_extension(destination, stage, saved)
                progress.record("Installed", EXTENSIONS[destination.name], str(destination))
        if plan.files:
            progress.step("Writing reviewed files")
            for target, before, content in plan.files:
                if fingerprint(target) != before:
                    raise ValueError(f"File changed after review: {target}")
                put_file(target, content, saved)
                progress.record("Applied", "File", str(target))
        if plan.profile_paths:
            saved.record_profile_files(plan.profile_paths)
        if plan.settings:
            from gnome.apply import write_settings

            progress.step("Writing reviewed GNOME settings")
            values = {key: after for key, _, after in plan.settings}
            with saved.record_settings(values):
                for key, before, _ in plan.settings:
                    if saved.data["settings"][key]["before"] != before:
                        raise ValueError(f"Setting changed after review: {key}")
                write_settings(values)
            progress.record("Applied", "GNOME settings", f"{len(values)} keys")
    except (OSError, ValueError, subprocess.CalledProcessError, KeyboardInterrupt):
        progress.finish(completed=False)
        raise
    progress.finish()
    if plan.extensions:
        print("Sign out and back in to load the new GNOME extensions.")


def choose_update(menu, profiles, desktop, staging):
    candidates = update_candidates(profiles, desktop)
    if not candidates:
        result = menu("No installed components to update", [
            ("Back to start", "Choose Install to apply a profile or Status to check your current setup."),
        ], note="No matching components were found for this desktop session.", can_go_back=True)
        return None if result is None else BACK
    names = sorted(candidates, key=lambda name: name == "shared")
    labels = {"desktop": "Desktop configuration", **{key: item[0] for key, item in COMPONENT_DETAILS.items()}}
    descriptions = {name: ", ".join(labels[part] for part in parts) for name, parts in candidates.items()}
    items = [(name, descriptions[name]) for name in names]
    cursor = 0
    while True:
        result = menu("Profiles to update", items, cursor=cursor, can_go_back=True)
        if result is None or result is BACK:
            return result
        cursor, = result
        name = names[cursor]
        plan = build_update(name, candidates[name], profiles[name], staging=staging)
        rows = plan.review_rows()
        note = f"Profile: {name}\nComponents: {descriptions[name]}"
        if not rows:
            action = menu("No update needed", [("Back to profiles", "All selected files and settings already match.")],
                          note=note, can_go_back=True)
            if action is None:
                return None
            continue
        changes = len(rows)
        rows.append(("Apply update", "Back up and apply the reviewed changes."))
        action = menu("Review update", rows, note=note + f"\n{changes} changes. Enter opens full details.",
                      can_go_back=True, inspect_rows=range(changes))
        if action is None:
            return None
        if action == (changes,):
            return plan


def session_settings(fish, report=None):
    from gi.repository import Gio, GLib

    shell = Gio.Settings.new("org.gnome.shell")
    media = Gio.Settings.new(KEYBINDINGS)
    paths = media.get_strv("custom-keybindings")
    occupied = False
    for path in paths:
        shortcut = Gio.Settings.new_with_path(KEYBINDINGS + ".custom-keybinding", path)
        if shortcut.get_string("binding").lower() == "<super>q":
            occupied = True
            if report and shortcut.get_string("command") != "kgx":
                report("Super+Q is already assigned. Kept your existing shortcut.")
            break

    settings = configparser.ConfigParser(interpolation=None)
    settings.add_section("org/gnome/shell")
    enabled = [uuid for uuid in shell.get_strv("enabled-extensions") if uuid not in OTHER_DOCKS]
    disabled = [uuid for uuid in shell.get_strv("disabled-extensions") if uuid not in EXTENSIONS]
    settings["org/gnome/shell"]["enabled-extensions"] = GLib.Variant("as", list(dict.fromkeys(
        enabled + list(EXTENSIONS)))).print_(True)
    settings["org/gnome/shell"]["disabled-extensions"] = GLib.Variant("as", list(dict.fromkeys(
        disabled + sorted(OTHER_DOCKS)))).print_(True)
    settings["org/gnome/shell"]["disable-user-extensions"] = "false"
    if fish:
        settings["org/gnome/Console"] = {"shell": "['fish']"}
    if not occupied and TERMINAL_PATH not in paths:
        settings[KEYBINDINGS.replace(".", "/")] = {
            "custom-keybindings": GLib.Variant("as", paths + [TERMINAL_PATH]).print_(True),
        }
        settings[TERMINAL_PATH.strip("/")] = {
            "name": "'Terminal'", "command": "'kgx'", "binding": "'<Super>q'",
        }

    return {f"/{section}/{key}": value for section in settings.sections()
            for key, value in settings[section].items()}


def configure_session(saved, fish, report):
    from gnome.apply import plan_appearance, write_settings

    settings, console = plan_appearance()
    settings.update(session_settings(fish, report))
    with saved.record_settings(settings):
        write_settings(settings)
    return ("Desktop and Console appearance settings applied." if console else
            "Desktop appearance applied. The terminal palette requires GNOME Console 51 or newer.")


def gnome_major():
    version = re.search(r"GNOME Shell (\d+)", run("gnome-shell", "--version"))
    if not version:
        raise ValueError("Could not determine the installed GNOME Shell version.")
    return version.group(1)


def install_profile(name, components, profile, install_deps, apps=()):
    gnome = name == "gnome" and "desktop" in components
    fish = "fish" in components
    home = Path.home()
    config = Path(os.environ.get("XDG_CONFIG_HOME", home / ".config"))
    data = Path(os.environ.get("XDG_DATA_HOME", home / ".local/share"))
    state = backup_state()
    progress = InstallProgress(name)
    try:
        progress.step("Checking prerequisites")
        files = (profile_files(profile.directory, config, data)
                 if "desktop" in components and profile.directory else [])
        major = gnome_major() if gnome else None
        packages = install_dependencies(install_deps, gnome, fish, progress.detail)
        if packages:
            progress.record("Installed", "System packages", ", ".join(packages))
        else:
            progress.detail("Required packages are available.")

        with tempfile.TemporaryDirectory(prefix="midnight-gnome-") as staging:
            installs = {}
            if gnome:
                progress.step("Preparing GNOME extensions")
                installs = prepare_extensions(major, data, Path(staging), progress)

            if apps:
                progress.step("Installing selected apps")
                install_apps(apps, progress)

            progress.step("Preparing backups")
            state.mkdir(parents=True, exist_ok=True)
            directory = Path(tempfile.mkdtemp(prefix="backup-", dir=state))
            saved = Backup(directory, name, components)
            progress.backup = directory
            progress.detail(str(directory))

            if installs:
                progress.step("Installing GNOME extensions")
            for destination, stage in installs.items():
                install_extension(destination, stage, saved)
                extension = EXTENSIONS[destination.name]
                progress.detail(f"Installed {extension}.")
                progress.record("Installed", extension, "GNOME extension")

            if files:
                progress.step(f"Copying {name} desktop configuration")
                changed = sum(put_file(destination, source.read_bytes(), saved)
                              for source, destination in files)
                saved.record_profile_files(destination for _, destination in files)
                progress.record("Applied" if changed else "Unchanged", "Desktop configuration",
                                f"{changed} of {len(files)} files updated")
            if fish:
                progress.step("Setting up the Fish prompt")
                changed = put_file(*fish_file(config), saved)
                progress.record("Applied" if changed else "Unchanged", "Fish prompt",
                                "folder and Git branch")
            if "firefox" in components:
                progress.step("Setting up Firefox styling")
                changed = install_firefox(config, saved)
                if changed is None:
                    progress.record("Skipped", "Firefox styling",
                                    "no profile found. Open Firefox once and rerun setup.")
                else:
                    progress.record("Applied" if changed else "Unchanged", "Firefox styling",
                                    "round window buttons")
            if gnome:
                progress.step("Applying GNOME and GTK appearance")
                for destination, content in gnome_files(config, data):
                    put_file(destination, content, saved)
                result = configure_session(saved, fish, progress.detail)
                progress.record("Applied", "GNOME appearance", result)
    except (OSError, ValueError, subprocess.CalledProcessError, zipfile.BadZipFile, KeyboardInterrupt):
        progress.finish(completed=False)
        raise
    progress.finish()
    if installs:
        print("Sign out and back in to load the new GNOME extensions.")


def start_menu(menu, profiles, desktop, staging):
    items = [
        ("Install", "Choose a desktop profile and the components you want to apply."),
        ("Restore", "Review and undo a previous installation from its backup."),
        ("Status", "Check installed desktop profiles and shared components."),
        ("Update", "Apply the latest checkout to a profile and components you already use."),
        ("Download apps", "Choose and install software from your distro or Flathub."),
    ]
    cursor = 0
    while True:
        action = menu("Midnight GNOME setup", items, cursor=cursor)
        if action is None:
            return None
        cursor = action[0]
        if cursor == 0:
            choice = choose_install(menu, profiles, desktop, can_go_back=True)
            operation = "install"
        elif cursor == 1:
            backups = list_backups(backup_state())
            if not backups:
                choice = menu("No restorable backups", [
                    ("Back to start", "Install a profile to create a backup that can be restored here."),
                ], can_go_back=True)
                if choice is None:
                    return None
                continue
            choice = choose_backup(menu, backups, can_go_back=True)
            operation = "restore"
        elif cursor == 2:
            rows = status_items(profiles)
            rows.append(("Back to start", "Return to the main menu."))
            highlighted = 0
            while True:
                result = menu("Installation status", rows, cursor=highlighted, can_go_back=True,
                              note=f"Desktop session: {desktop or 'Unknown'}")
                if result is None:
                    return None
                if result is BACK or result[0] == len(rows) - 1:
                    break
                highlighted = result[0]
            continue
        elif cursor == 3:
            choice = choose_update(menu, profiles, desktop, staging)
            operation = "update"
        else:
            choice = choose_app_install(menu)
            operation = "apps"
        if choice is not BACK:
            return (operation, choice) if choice is not None else None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--list", action="store_true", help="List available profiles and their components.")
    actions.add_argument("--restore", action="store_true", help="Review and restore a previous install from a backup.")
    actions.add_argument("--status", action="store_true", help="Show installed profiles and components.")
    parser.add_argument("--profile", help="Select a profile. Defaults to GNOME on GNOME, shared elsewhere.")
    filters = parser.add_mutually_exclusive_group()
    filters.add_argument("--only", action="append", metavar="COMPONENT", help="Install only this component. Repeat to add more.")
    filters.add_argument("--skip", action="append", metavar="COMPONENT", help="Skip this component. Repeat to skip more.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--interactive", action="store_true", help="Show the terminal menu.")
    mode.add_argument("--non-interactive", action="store_true", help="Use defaults and flags without opening the menu.")
    parser.add_argument("--install-deps", action="store_true",
                        help="Install missing packages with pacman, dnf, or apt using sudo.")
    args = parser.parse_args()
    if args.restore:
        if os.geteuid() == 0:
            parser.error("Restore as the regular user who ran setup.")
        if args.profile or args.only or args.skip or args.non_interactive or args.install_deps:
            parser.error("Run --restore without install options.")
        if not (sys.stdin.isatty() and sys.stdout.isatty()):
            parser.error("--restore requires a terminal so you can review the backup.")
        backups = list_backups(backup_state())
        if not backups:
            print("No restorable backups found.")
            return
        try:
            backup = terminal_menu(lambda menu: choose_backup(menu, backups))
        except (EOFError, KeyboardInterrupt):
            backup = None
        if backup is None:
            print("\nRestore cancelled.")
        else:
            restore_backup(backup)
        return
    profiles = discover(ROOT / "profiles")
    if args.list:
        for name, profile in profiles.items():
            print(f"{name}: {profile.description} ({', '.join(profile.components)})")
        return
    desktop = os.environ.get("XDG_CURRENT_DESKTOP", "")
    if args.status:
        if args.profile or args.only or args.skip or args.interactive or args.install_deps:
            parser.error("Run --status without install options.")
        print(f"Desktop session: {desktop or 'Unknown'}")
        for label, detail in status_items(profiles):
            print(f"{label}\n  {detail}")
        return
    if os.geteuid() == 0:
        parser.error("Run as your regular user.")
    name = args.profile or default_profile(desktop)
    if name not in profiles:
        parser.error(f"Unknown profile {name!r}. Run --list to see what's available.")
    chosen_by_flag = args.profile or args.only or args.skip
    use_menu = args.interactive or (
        not args.non_interactive and not chosen_by_flag and sys.stdin.isatty() and sys.stdout.isatty()
    )
    if args.interactive and (args.only or args.skip):
        parser.error("Choose components in the menu or use --only or --skip.")
    if args.interactive and not (sys.stdin.isatty() and sys.stdout.isatty()):
        parser.error("--interactive requires a terminal. Use --profile, --only, or --skip when redirecting input.")
    if use_menu:
        with tempfile.TemporaryDirectory(prefix="midnight-review-") as staging:
            try:
                if args.profile:
                    selected = terminal_menu(lambda menu: choose_install(menu, profiles, desktop, args.profile))
                    choice = ("install", selected) if selected is not None else None
                else:
                    choice = terminal_menu(lambda menu: start_menu(menu, profiles, desktop, Path(staging)))
            except (EOFError, KeyboardInterrupt):
                choice = None
            if choice is None:
                print("\nSetup cancelled.")
                return
            operation, selected = choice
            if operation == "restore":
                restore_backup(selected)
                return
            if operation == "update":
                apply_update(selected, profiles[selected.name])
                return
            if operation == "apps":
                progress = InstallProgress(None)
                progress.step("Installing selected apps")
                try:
                    install_apps(selected, progress)
                except (OSError, ValueError, subprocess.CalledProcessError, KeyboardInterrupt):
                    progress.finish(completed=False)
                    raise
                progress.finish()
                return
            name, components, apps = selected
    else:
        components = select(profiles[name], args.only, args.skip)
        apps = ()
    profile = profiles[name]
    if "desktop" in components and not desktop_available(profile, desktop):
        parser.error(f"Run the desktop component of {name} in one of these sessions: {', '.join(profile.sessions)}.")
    install_profile(name, components, profile, args.install_deps, apps)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nMidnight GNOME: installation interrupted.", file=sys.stderr)
        raise SystemExit(130) from None
    except (OSError, ValueError, subprocess.CalledProcessError, zipfile.BadZipFile) as error:
        raise SystemExit(f"Midnight GNOME: {error}") from None
