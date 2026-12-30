"""Optional app catalog and package-manager installs for the setup wizard."""
from dataclasses import dataclass
import shutil
import subprocess


PACKAGE_MANAGERS = (("pacman", "-S", "--needed"), ("dnf", "install"), ("apt-get", "install"))
FLATHUB = "https://dl.flathub.org/repo/flathub.flatpakrepo"


@dataclass(frozen=True)
class App:
    name: str
    description: str
    executable: str
    package: str = ""
    pacman_package: str = ""
    flatpak_id: str = ""


APPS = (
    App("Neovim", "Terminal editor for code and text. Installed from your distro's repositories.",
        "nvim", package="neovim"),
    App("LibreOffice", "Office suite for documents, spreadsheets, and slides. Uses your distro's repositories.",
        "libreoffice", package="libreoffice", pacman_package="libreoffice-fresh"),
    App("VSCodium", "Code editor with extensions. Installed for your user from Flathub.",
        "codium", flatpak_id="com.vscodium.codium"),
    App("Discord", "Text and voice chat. Installed for your user from Flathub.",
        "discord", flatpak_id="com.discordapp.Discord"),
    App("ripgrep", "Fast text search across folders and source code. Uses your distro's repositories.",
        "rg", package="ripgrep"),
    App("Pika Backup", "Schedule encrypted backups of personal files. Installed from Flathub.",
        "pika-backup", flatpak_id="org.gnome.World.PikaBackup"),
    App("VLC", "Play videos, music, and streams. Uses your distro's repositories.",
        "vlc", package="vlc"),
    App("Bitwarden", "Manage passwords and passkeys. Installed from Flathub.",
        "bitwarden", flatpak_id="com.bitwarden.desktop"),
    App("LocalSend", "Send files between nearby devices over your local network. Installed from Flathub.",
        "localsend", flatpak_id="org.localsend.localsend_app"),
    App("PDF Arranger", "Merge, split, and reorder PDF pages. Installed from Flathub.",
        "pdfarranger", flatpak_id="com.github.jeromerobert.pdfarranger"),
    App("Planify", "Organize tasks, projects, and recurring reminders. Installed from Flathub.",
        "planify", flatpak_id="io.github.alainm23.planify"),
    App("Extension Manager", "Browse, update, and manage GNOME Shell extensions. Installed from Flathub.",
        "extension-manager", flatpak_id="com.mattjakeman.ExtensionManager"),
    App("GitHub CLI", "Manage pull requests, issues, and workflow runs from the terminal.",
        "gh", package="gh", pacman_package="github-cli"),
    App("fzf", "Find files, commands, and other entries with fuzzy search in the terminal.",
        "fzf", package="fzf"),
    App("jq", "Read, filter, and transform JSON from the command line.",
        "jq", package="jq"),
    App("Bruno", "Test APIs and keep request collections as project files. Installed from Flathub.",
        "bruno", flatpak_id="com.usebruno.Bruno"),
)


def install_apps(apps, progress):
    manager = next((args for args in PACKAGE_MANAGERS if shutil.which(args[0])), None)

    def install_native(package):
        if manager is None:
            raise ValueError(f"Install {package} with your distro's package manager and rerun setup.")
        subprocess.run(["sudo", *manager, package], check=True)

    flatpak_ready = False
    for app in apps:
        if shutil.which(app.executable):
            progress.record("Reused", app.name, "already installed")
            continue
        if app.flatpak_id:
            if not shutil.which("flatpak"):
                install_native("flatpak")
                progress.record("Installed", "Flatpak", manager[0])
            found = subprocess.run(["flatpak", "info", "--show-ref", app.flatpak_id],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if found.returncode == 0:
                progress.record("Reused", app.name, "already installed as a Flatpak")
                continue
            progress.detail(f"Installing {app.name}.")
            if not flatpak_ready:
                subprocess.run(["flatpak", "remote-add", "--user", "--if-not-exists", "flathub", FLATHUB],
                               check=True)
                flatpak_ready = True
            subprocess.run(["flatpak", "install", "--user", "--noninteractive", "--app",
                            "flathub", app.flatpak_id], check=True)
            progress.record("Installed", app.name, "Flathub")
        else:
            progress.detail(f"Installing {app.name}.")
            package = app.pacman_package if manager and manager[0] == "pacman" and app.pacman_package else app.package
            install_native(package)
            progress.record("Installed", app.name, manager[0])
