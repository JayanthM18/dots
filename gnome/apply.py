#!/usr/bin/env python3
"""Apply the GNOME settings from this repository to the current user."""
from pathlib import Path
import configparser
import io
import os
import subprocess

from gi.repository import GLib

HERE = Path(__file__).resolve().parent
BLUR_UUID = "blur-my-shell@aunetx"


def get_setting(schema, key, user_extension=None, staged_schemas=None):
    command = ["gsettings"]
    if staged_schemas is not None:
        command.extend(["--schemadir", str(staged_schemas)])
    elif user_extension:
        data_home = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share"))
        system_data = os.environ.get("XDG_DATA_DIRS", "/usr/local/share:/usr/share")
        for data in (data_home, *(Path(path) for path in system_data.split(":") if path)):
            schemas = data / "gnome-shell/extensions" / user_extension / "schemas"
            if (schemas / "gschemas.compiled").is_file():
                command.extend(["--schemadir", str(schemas)])
                break
    return subprocess.check_output([*command, "get", schema, key], text=True).strip()


def merge(old, incoming):
    builder = GLib.VariantBuilder.new(old.get_type())
    for table in (old, incoming):
        for index in range(table.n_children()):
            entry = table.get_child_value(index)
            key = entry.get_child_value(0).get_string()
            if table is incoming or incoming.lookup_value(key, None) is None:
                builder.add_value(entry)
    return builder.end()


def appearance_settings(console=True):
    settings = configparser.ConfigParser(interpolation=None)
    settings.read(HERE / "appearance.dconf")
    if not console:
        settings.remove_section("org/gnome/Console")
    return {f"/{section}/{key}": value for section in settings.sections()
            for key, value in settings[section].items()}


def plan_appearance(blur_schemas=None):
    schemas = set(subprocess.check_output(["gsettings", "list-schemas"], text=True).splitlines())
    console = ("org.gnome.Console" in schemas and
               "custom-liveries" in subprocess.check_output(
                   ["gsettings", "list-keys", "org.gnome.Console"], text=True).splitlines())
    bundles = [
        ("org.gnome.shell.extensions.blur-my-shell", "pipelines",
         "a{sa{sv}}", "blur-pipelines.gvariant", BLUR_UUID),
    ]
    if console:
        bundles.append(("org.gnome.Console", "custom-liveries", "a{sv}", "console-livery.gvariant", None))
    settings = {}
    for schema, key, format_, file, extension in bundles:
        kind = GLib.VariantType.new(format_)
        schema_directory = blur_schemas if extension else None
        old = GLib.Variant.parse(kind, get_setting(schema, key, extension, schema_directory), None, None)
        incoming = GLib.Variant.parse(kind, (HERE / file).read_text(), None, None)
        path = "/" + schema.replace(".", "/") + "/" + key
        settings[path] = merge(old, incoming).print_(True)
    settings.update(appearance_settings(console))
    return settings, console


def write_settings(settings):
    if settings:
        payload = configparser.ConfigParser(interpolation=None)
        for path, value in settings.items():
            section, key = path[1:].rsplit("/", 1)
            if section not in payload:
                payload.add_section(section)
            payload[section][key] = value
        stream = io.StringIO()
        payload.write(stream, space_around_delimiters=False)
        subprocess.run(["dconf", "load", "/"], input=stream.getvalue(), text=True, check=True)


def main():
    if os.geteuid() == 0:
        raise SystemExit("Run this script in your GNOME session as your regular user.")
    settings, console = plan_appearance()
    write_settings(settings)
    if console:
        print("Desktop and Console appearance settings applied.")
    else:
        print("Desktop appearance applied. The terminal palette requires GNOME Console 51 or newer.")


if __name__ == "__main__":
    main()
