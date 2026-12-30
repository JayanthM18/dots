"""Profile discovery and component selection for the dotfiles installer."""
from dataclasses import dataclass
import json
from pathlib import Path
import re
from textwrap import wrap
from installer_apps import APPS

SHARED = ("fish", "firefox")
COMPONENT_DETAILS = {
    "fish": ("Fish prompt", "Shows your current folder and Git branch, with a red arrow after a failed command."),
    "firefox": ("Firefox window controls", "Adds round traffic-light buttons to your existing Firefox profile."),
}


@dataclass(frozen=True)
class Profile:
    description: str
    components: tuple[str, ...]
    sessions: tuple[str, ...] = ()
    directory: Path | None = None


def discover(root):
    profiles = {
        "gnome": Profile("Dark glass menus, a bottom dock, rounded window controls, and Console colors. "
                         "Also includes optional Fish and Firefox styling.", ("desktop", *SHARED), ("GNOME",)),
        "shared": Profile("Fish prompt and Firefox styling for any desktop session.", SHARED),
    }
    for manifest in sorted(root.glob("*/profile.json")):
        name = manifest.parent.name
        if name in profiles or not re.fullmatch(r"[a-z0-9][a-z0-9-]*", name):
            raise ValueError(f"Invalid or duplicate profile name: {name}")
        if manifest.is_symlink() or manifest.parent.is_symlink():
            raise ValueError(f"Profile links are unsupported: {manifest}")
        spec = json.loads(manifest.read_text())
        if not isinstance(spec, dict) or set(spec) - {"description", "sessions", "include"}:
            raise ValueError(f"Unknown fields in {manifest}")
        description = spec.get("description", "")
        sessions = spec.get("sessions", [])
        include = spec.get("include", [])
        if not isinstance(description, str) or not description.strip():
            raise ValueError(f"Add a description to {manifest}")
        if not isinstance(sessions, list) or any(not isinstance(x, str) or not x.strip() for x in sessions):
            raise ValueError(f"Expected a list of desktop session names in {manifest}")
        if not isinstance(include, list) or any(x not in SHARED for x in include):
            raise ValueError(f"Only fish and firefox may be included in {manifest}")
        profiles[name] = Profile(description, tuple(dict.fromkeys(["desktop", *include])),
                                 tuple(sessions), manifest.parent)
    return profiles


def default_profile(desktop):
    return "gnome" if "gnome" in session_names(desktop) else "shared"


def session_names(desktop):
    return {part.strip().casefold() for part in desktop.split(":") if part.strip()}


def desktop_available(profile, desktop):
    return not profile.sessions or bool(
        session_names(desktop).intersection(label.casefold() for label in profile.sessions)
    )


BACK = object()


def terminal_menu(flow):
    try:
        import curses
    except ImportError as error:
        raise ValueError("The terminal menu requires Python curses. Use --non-interactive for flags.") from error

    def view_details(screen, palette, title, description):
        top = 0
        while True:
            rows, columns = screen.getmaxyx()
            screen.erase()
            width = max(1, columns - 4)
            height = max(1, rows - 3)
            lines = [line for paragraph in description.split("\n")
                     for line in (wrap(paragraph, width, drop_whitespace=False) or [""])]
            end = max(0, len(lines) - height)
            top = min(top, end)
            if rows >= 4 and columns >= 8:
                screen.addnstr(0, 2, title, width, palette["title"] | curses.A_BOLD)
                for index, line in enumerate(lines[top:top + height], 1):
                    screen.addnstr(index, 2, line, width)
                screen.addnstr(rows - 1, 2, "Up/Down or PgUp/PgDn: scroll   Enter/B/Esc: back",
                               width, palette["help"])
            screen.refresh()
            key = screen.getch()
            if key in (-1, 10, 13, 27, curses.KEY_ENTER, curses.KEY_LEFT, ord("b"), ord("B"), ord("q"), ord("Q")):
                return
            steps = {curses.KEY_UP: -1, curses.KEY_DOWN: 1, curses.KEY_PPAGE: -height,
                     curses.KEY_NPAGE: height}
            top = max(0, min(end, top + steps.get(key, 0)))

    def menu(screen, palette, title, items, *, cursor=0, checked=None, note="", can_go_back=False,
             inspect_rows=(), allow_empty=False):
        multiple = checked is not None
        selected = set(checked or ())
        top = 0
        message = ""
        controls = ("Up/Down: move  Space: toggle  Enter: confirm" if multiple
                    else "Up/Down: move  Enter: confirm")
        while True:
            rows, columns = screen.getmaxyx()
            screen.erase()
            width = max(1, columns - 4)
            note_lines = [line for paragraph in (message or note).splitlines()
                          for line in wrap(paragraph, width)] or ["─" * width]
            items_start = len(note_lines) + 1
            fits = rows >= 9 + len(note_lines) and columns >= 28
            if fits:
                detail_rows = min(3, rows - 8 - len(note_lines))
                detail_header = rows - detail_rows - 3
                visible = detail_header - items_start - 1
                top = max(0, min(top, cursor), cursor - visible + 1)
                screen.addnstr(0, 2, title, width, palette["title"] | curses.A_BOLD)
                for index, line in enumerate(note_lines, 1):
                    screen.addnstr(index, 2, line, width,
                                   palette["detail"] if message or note else curses.A_DIM)
                for offset, (label, _) in enumerate(items[top:top + visible]):
                    index = top + offset
                    marker = "> " if index == cursor else "  "
                    checkbox = ("[x] " if index in selected else "[ ] ") if multiple else ""
                    row = items_start + offset
                    if index == cursor:
                        screen.addnstr(row, 2, (marker + checkbox + label).ljust(width), width,
                                       curses.A_REVERSE | curses.A_BOLD)
                    else:
                        prefix = marker + checkbox
                        screen.addnstr(row, 2, prefix, len(prefix),
                                       palette["checked"] if index in selected else curses.A_NORMAL)
                        screen.addnstr(row, 2 + len(prefix), label, width - len(prefix))
                label, description = items[cursor]
                screen.addnstr(detail_header - 1, 2, "─" * width, width, curses.A_DIM)
                screen.addnstr(detail_header, 2, label, width, palette["detail"] | curses.A_BOLD)
                for offset, line in enumerate(wrap(description, width, max_lines=detail_rows,
                                                   placeholder="…"), 1):
                    screen.addnstr(detail_header + offset, 2, line, width)
                short_controls = "Arrows / Space / Enter" if multiple else "Arrows / Enter"
                screen.addnstr(rows - 2, 2, controls if len(controls) <= width else short_controls,
                               width, palette["help"])
                exit_controls = "B: back   Esc/q: cancel" if can_go_back else "Esc or q: cancel"
                screen.addnstr(rows - 1, 2, exit_controls, width, palette["help"])
            elif columns > 1:
                screen.addnstr(0, 0, "Resize terminal or press Esc.", columns - 1)
            screen.refresh()
            key = screen.getch()
            if key in (-1, 27, ord("q"), ord("Q")):
                return None
            if can_go_back and key in (curses.KEY_LEFT, ord("b"), ord("B")):
                return BACK
            if not fits:
                continue
            if key in (curses.KEY_UP, curses.KEY_DOWN):
                cursor = (cursor + (-1 if key == curses.KEY_UP else 1)) % len(items)
                message = ""
            elif multiple and key == ord(" "):
                selected.symmetric_difference_update({cursor})
                message = ""
            elif key in (10, 13, curses.KEY_ENTER):
                if cursor in inspect_rows:
                    view_details(screen, palette, "Change details", items[cursor][1])
                    continue
                if not multiple:
                    return (cursor,)
                if selected or allow_empty:
                    return tuple(sorted(selected))
                message = "Select at least one component."

    def choose(screen):
        try:
            curses.curs_set(0)
        except curses.error:
            pass

        colors = {"title": curses.COLOR_CYAN, "detail": curses.COLOR_MAGENTA,
                  "checked": curses.COLOR_GREEN, "help": curses.COLOR_BLUE}
        palette = dict.fromkeys(colors, curses.A_NORMAL)
        if curses.has_colors():
            try:
                curses.use_default_colors()
                for index, (role, color) in enumerate(colors.items(), 1):
                    curses.init_pair(index, color, -1)
                    palette[role] = curses.color_pair(index)
            except curses.error:
                palette = dict.fromkeys(colors, curses.A_NORMAL)

        def show(*args, **options):
            return menu(screen, palette, *args, **options)

        return flow(show)

    try:
        return curses.wrapper(choose)
    except curses.error as error:
        raise ValueError("The terminal menu could not start. Use a regular terminal or --non-interactive.") from error


def choose_apps(menu, checked=(), *, allow_empty=False):
    return menu("Choose apps", [(app.name, app.description) for app in APPS],
                checked=checked, allow_empty=allow_empty, can_go_back=True,
                note="Check the apps you want. Selected apps are listed before installation.")


def choose_app_install(menu):
    checked = ()
    while True:
        selected = choose_apps(menu, checked)
        if selected is None or selected is BACK:
            return selected
        checked = selected
        apps = tuple(APPS[index] for index in checked)
        names = ", ".join(app.name for app in apps)
        action = menu("Review apps", [
            ("Download and install", "Install the checked apps. Native packages may prompt for sudo."),
            ("Edit selection", "Return to the checklist."),
        ], note=f"Selected apps: {names}", can_go_back=True)
        if action is None:
            return None
        if action == (0,):
            return apps


def choose_install(menu, profiles, desktop, name=None, *, can_go_back=False):
    chosen_name = name or default_profile(desktop)
    pick_profile = name is None
    selections = {}
    apps = ()
    options = tuple(profiles)
    profile_items = [(key, profile.description) for key, profile in profiles.items()]
    review_items = [
        ("Install", "Apply the selected components and save a backup of anything replaced."),
        ("Edit components", "Return to the checklist and adjust the current selection."),
        ("Change profile", "Return to the profile list and choose a different setup."),
        ("Choose apps", "Select optional software using Space. Flatpak apps use the Flathub user remote."),
    ]
    while True:
        if pick_profile:
            chosen = menu("Desktop profiles", profile_items, cursor=options.index(chosen_name),
                          can_go_back=can_go_back)
            if chosen is None or chosen is BACK:
                return chosen
            chosen_name = options[chosen[0]]
        pick_profile = True

        profile = profiles[chosen_name]
        components = profile.components
        note = "Select the components you want to install."
        if not desktop_available(profile, desktop):
            components = tuple(component for component in components if component != "desktop")
            note = f"Desktop setup requires: {', '.join(profile.sessions)}."
        if not components:
            raise ValueError(f"No components for {chosen_name} are available in this session.")

        desktop_description = (
            "Applies the shell theme, dock, glass menus, GTK window controls, and Console settings."
            if chosen_name == "gnome" else
            "Copies this profile’s files to your config and data directories, with backups of replaced files."
        )
        details = {"desktop": ("Desktop appearance and settings", desktop_description), **COMPONENT_DETAILS}
        items = [details[part] for part in components]
        while True:
            chosen = menu(f"Components for {chosen_name}", items,
                          checked=selections.get(chosen_name, range(len(components))),
                          note=note, can_go_back=True)
            if chosen is None:
                return None
            if chosen is BACK:
                break
            selections[chosen_name] = chosen
            picked = tuple(components[i] for i in chosen)
            labels = ", ".join(items[i][0] for i in chosen)
            while True:
                app_names = ", ".join(APPS[i].name for i in apps) or "None selected"
                summary = f"Profile: {chosen_name}\nComponents: {labels}\nApps: {app_names}"
                action = menu("Review installation", review_items, note=summary, can_go_back=True)
                if action is None:
                    return None
                if action != (3,):
                    break
                picked_apps = choose_apps(menu, apps, allow_empty=True)
                if picked_apps is None:
                    return None
                if picked_apps is not BACK:
                    apps = picked_apps
            if action is BACK or action == (1,):
                continue
            if action == (2,):
                break
            return chosen_name, picked, tuple(APPS[i] for i in apps)


def select(profile, only, skip):
    options = set(only or skip or [])
    unknown = options - set(profile.components)
    if unknown:
        raise ValueError("Components unavailable for this profile: " + ", ".join(sorted(unknown)))
    components = tuple(part for part in profile.components
                       if (not only or part in options) and (not skip or part not in options))
    if not components:
        raise ValueError("Select at least one component.")
    return components


def profile_files(directory, config, data):
    files = []
    for name, destination in (("config", config), ("data", data)):
        source = directory / name
        if source.is_symlink():
            raise ValueError(f"Profile links are unsupported: {source}")
        for path in sorted(source.rglob("*")):
            if path.is_symlink() or not (path.is_file() or path.is_dir()):
                raise ValueError(f"Expected a regular file or directory: {path}")
            if path.is_file():
                files.append((path, destination / path.relative_to(source)))
    if not files:
        raise ValueError(f"Add files under {directory}/config or data before installing this profile.")
    return files
