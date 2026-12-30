"""Record and restore changes made by the dotfiles installer."""
from contextlib import contextmanager
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
import shutil
import stat
import subprocess
import tempfile


def read_setting(path):
    return subprocess.check_output(["dconf", "read", path], text=True).strip()


def fingerprint(path):
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        return None
    if stat.S_ISLNK(mode):
        return f"link:{path.readlink()}"
    if stat.S_ISREG(mode):
        return f"file:{stat.S_IMODE(mode):o}:{sha256(path.read_bytes()).hexdigest()}"
    if stat.S_ISDIR(mode):
        entries = [(str(child.relative_to(path)),
                    "directory" if not child.is_symlink() and child.is_dir() else fingerprint(child))
                   for child in sorted(path.rglob("*"))]
        return "directory:" + sha256(json.dumps(entries).encode()).hexdigest()
    return "special"


def backup_file(directory, destination):
    if not destination.is_absolute() or destination == Path("/") or ".." in destination.parts:
        raise ValueError(f"Invalid backup destination: {destination}")
    return directory / "files" / destination.relative_to("/")


class Backup:
    def __init__(self, directory, profile, components):
        self.directory = directory
        self.manifest = directory / "manifest.json"
        self.data = {
            "profile": profile,
            "components": list(components),
            "created": datetime.now().astimezone().isoformat(timespec="seconds"),
            "files": {},
            "settings": {},
        }
        self.save()

    def save(self):
        with tempfile.NamedTemporaryFile(mode="w", dir=self.directory, delete=False) as stream:
            path = Path(stream.name)
            try:
                json.dump(self.data, stream, indent=2)
                stream.write("\n")
                stream.close()
                path.replace(self.manifest)
            finally:
                path.unlink(missing_ok=True)

    def record_path(self, destination, prepared, *, extension=False):
        files = self.data["files"]
        key = str(destination)
        saved = backup_file(self.directory, destination)
        before = fingerprint(destination)
        if key in files:
            entry = files[key]
            if before != entry["after"]:
                raise ValueError(f"File changed during installation: {destination}")
        else:
            if extension and before is not None:
                raise FileExistsError(f"Extension already exists: {destination}")
            if before is not None:
                if not before.startswith(("file:", "link:")):
                    raise ValueError(f"Cannot replace a non-file: {destination}")
                saved.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(destination, saved, follow_symlinks=False)
            entry = {"before": before, "extension": extension}
        entry["after"] = fingerprint(prepared)
        files[key] = entry
        self.save()

    def record_profile_files(self, paths):
        # Include files that already matched and did not need a restore snapshot.
        self.data["profile_files"] = {str(path): fingerprint(path) for path in paths}
        self.save()

    @contextmanager
    def record_settings(self, paths):
        entries = {key: {"before": read_setting(key)} for key in paths}
        self.data["settings"].update(entries)
        self.save()
        try:
            yield
        finally:
            for key, entry in entries.items():
                entry["after"] = read_setting(key)
            self.save()


def list_backups(state):
    backups = []
    for directory in state.glob("backup-*"):
        if not directory.is_dir() or directory.is_symlink():
            continue
        manifest = directory / "manifest.json"
        if manifest.is_file():
            data = json.loads(manifest.read_text())
            files = {path: entry for path, entry in data["files"].items()
                     if entry["before"] != entry["after"]}
            settings = {key: entry for key, entry in data["settings"].items()
                        if entry.get("after", None) != entry["before"]}
            legacy = False
        else:
            files = {}
            folder = directory / "files"
            for snapshot in folder.rglob("*"):
                if snapshot.is_symlink() or snapshot.is_file():
                    files[str(Path("/") / snapshot.relative_to(folder))] = {"before": fingerprint(snapshot)}
            previous = directory / "previous-settings.json"
            settings = ({key: {"before": value} for key, value in json.loads(previous.read_text()).items()}
                        if previous.is_file() else {})
            data = {"profile": "Legacy backup", "components": [],
                    "created": datetime.fromtimestamp(directory.stat().st_mtime).astimezone().isoformat()}
            legacy = True
        if files or settings:
            backups.append((directory, data, files, settings, legacy))
    return sorted(backups, key=lambda item: item[0].stat().st_mtime, reverse=True)


def installed_profile_names(state, profiles, roots):
    installed = set()
    for directory in state.glob("backup-*"):
        manifest = directory / "manifest.json"
        if directory.is_symlink() or not manifest.is_file():
            continue
        data = json.loads(manifest.read_text())
        name = data["profile"]
        if name not in profiles or name in installed or "desktop" not in data["components"]:
            continue
        files = data.get("profile_files")
        if files is None:
            files = {path: entry["after"] for path, entry in data["files"].items()
                     if Path(path) in profiles[name]}
        for path, previous in files.items():
            target = Path(path)
            if (previous and ".." not in target.parts
                    and any(target.is_relative_to(root) for root in roots)
                    and target.is_file() and fingerprint(target) == previous):
                installed.add(name)
                break
    return installed


def restore_file(directory, destination, entry):
    if entry["before"] is None:
        if entry.get("extension"):
            if destination.parent.parts[-2:] != ("gnome-shell", "extensions") or destination.is_symlink():
                raise ValueError(f"Unexpected extension location: {destination}")
            shutil.rmtree(destination)
        else:
            destination.unlink()
        return
    snapshot = backup_file(directory, destination)
    if fingerprint(snapshot) != entry["before"]:
        raise ValueError(f"Backup file has changed: {snapshot}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent) as temp:
        staged = Path(temp) / "original"
        shutil.copy2(snapshot, staged, follow_symlinks=False)
        staged.replace(destination)


def restore_backup(backup):
    directory, data, files, settings, legacy = backup
    counts = {"settings": 0, "files": 0, "removed": 0, "kept": 0, "unchanged": 0}
    print(f"Restoring {directory.name} ({data['profile']})", flush=True)
    for path, entry in settings.items():
        if not path.startswith("/") or not path.rsplit("/", 1)[1] or ".." in path.split("/"):
            raise ValueError(f"Invalid setting path: {path}")
        current = read_setting(path)
        if current == entry["before"]:
            counts["unchanged"] += 1
        elif not legacy and current != entry.get("after"):
            print(f"  Kept later change: {path}")
            counts["kept"] += 1
        else:
            args = ["write", path, entry["before"]] if entry["before"] else ["reset", path]
            subprocess.run(["dconf", *args], check=True)
            counts["settings"] += 1
    # Disable newly added shell extensions through settings before removing their files.
    for path, entry in reversed(tuple(files.items())):
        target = Path(path)
        backup_file(directory, target)
        current = fingerprint(target)
        if current == entry["before"]:
            counts["unchanged"] += 1
        elif not legacy and current != entry["after"]:
            print(f"  Kept later change: {target}")
            counts["kept"] += 1
        else:
            restore_file(directory, target, entry)
            counts["removed" if entry["before"] is None else "files"] += 1
    print(f"Files restored: {counts['files']} | Settings restored: {counts['settings']} | "
          f"Items removed: {counts['removed']}")
    if counts["kept"] or counts["unchanged"]:
        print(f"Later changes kept: {counts['kept']} | Already restored: {counts['unchanged']}")
    if counts["settings"]:
        print("Sign out and back in to reload GNOME Shell.")


def choose_backup(menu, backups, *, can_go_back=False):
    from installer_profiles import BACK

    items = []
    for directory, data, files, settings, legacy in backups:
        date = datetime.fromisoformat(data["created"]).strftime("%Y-%m-%d %H:%M")
        components = ", ".join(data["components"]) or "older setup"
        items.append((f"{date}  {data['profile']}  ({directory.name})",
                      f"{components}. {len(files)} recorded files or extensions and "
                      f"{len(settings)} settings." + (" Limited legacy backup." if legacy else "")))
    cursor = 0
    while True:
        selected = menu("Restore a backup", items, cursor=cursor, can_go_back=can_go_back)
        if selected is None or selected is BACK:
            return selected
        cursor = selected[0]
        backup = backups[cursor]
        directory, data, files, settings, legacy = backup
        created = sum(entry["before"] is None for entry in files.values())
        note = (f"Backup: {directory.name} ({data['profile']})\n"
                f"Saved files: {len(files) - created} | Created items: {created} | Settings: {len(settings)}")
        explanation = ("Older backups can replace newer edits to saved files and settings. "
                       "They cannot remove files setup created." if legacy else
                       "Restore recorded files and settings that still match the installation. "
                       "Items edited afterward are kept.")
        action = menu("Review restore", [("Restore backup", explanation),
                                         ("Choose a different backup", "Return to the backup list.")],
                      cursor=int(legacy), note=note, can_go_back=True)
        if action is None:
            return None
        if action is BACK or action == (1,):
            continue
        return backup
