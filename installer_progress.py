"""Live installation log and summary for the desktop setup CLI."""
import os
import sys


class InstallProgress:
    def __init__(self, profile, *, updating=False):
        self.profile = profile
        self.updating = updating
        self.step_number = 0
        self.current = None
        self.backup = None
        self.results = []
        self.color = sys.stdout.isatty() and os.environ.get("TERM") != "dumb" and "NO_COLOR" not in os.environ
        action = "Updating" if updating else "Installing"
        title = f"{action} profile: {profile}" if profile is not None else "Installing apps"
        self.log(self.style(title, "1;36"))

    def style(self, text, color):
        return f"\033[{color}m{text}\033[0m" if self.color else text

    def log(self, text):
        print(text, flush=True)

    def step(self, label):
        self.step_number += 1
        self.current = label
        self.log(f"\n{self.style(f'[{self.step_number}] {label}', '1;36')}")

    def detail(self, message):
        self.log(f"    {message}")

    def record(self, status, item, detail):
        self.results.append((status, item, detail))

    def finish(self, *, completed=True):
        action = "Update" if self.updating else "Installation"
        title = f"{action} summary: {self.profile}" if self.profile is not None else "App installation summary"
        self.log(f"\n{self.style(title, '1;36')}")
        if not completed:
            self.log(self.style(f"  Stopped at: {self.current}", "1;31"))
        colors = {"Installed": "32", "Applied": "32", "Unchanged": "36", "Skipped": "33", "Reused": "36"}
        for status, item, detail in self.results:
            self.log(f"  {self.style(status, colors[status])}  {item} — {detail}")
        if self.backup is not None:
            self.log(f"  Backup: {self.backup}")
