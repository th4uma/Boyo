from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from pathlib import Path
from .runtime_paths import application_dir, runtime_home


def default_workspace():
    app = application_dir()
    if getattr(sys, 'frozen', False):
        return app
    if app.name.casefold() == 'repo' and app.parent.parent.name.casefold() == 'tools':
        return app.parent.parent.parent
    return app


DEFAULTS = {
    "workspace": str(default_workspace()),
    "strength": "保守",
    "quality_sensitivity": "标准",
    "delay_ms": 0,
    "analysis_workers": 0,
    "performance_version": 2,
    "page_size": 60,
    "set_size": 9,
    "second_cover": False,
    "all_review_large": True,
    "auto_advance": False,
}


@dataclass
class Runtime:
    home: Path

    @classmethod
    def default(cls):
        # Read the previous key for existing launchers; children receive BOYO_LOCAL.
        return cls(runtime_home())

    def prepare(self):
        for name in ("data", "cache/thumbs", "models", "logs", "tmp", "settings"):
            (self.home / name).mkdir(parents=True, exist_ok=True)

    @property
    def db_path(self):
        return self.home / "data" / "library.sqlite3"

    def database(self, workspace):
        from .portability import database_for
        return database_for(self, workspace)

    def settings(self):
        settings = dict(DEFAULTS)
        p = self.home / "settings" / "settings.json"
        try:
            text = p.read_text(encoding="utf-8")
        except FileNotFoundError:
            from .portability import read_binding
            entries=read_binding(self)["entries"]
            if len(entries)==1:settings["workspace"]=entries[0]["root"]
        else:
            saved = json.loads(text)
            if not isinstance(saved, dict): raise ValueError("设置应为对象")
            if "performance_version" not in saved and saved.get("delay_ms") == 60:
                saved["delay_ms"] = 0
            settings.update(saved)
            settings["performance_version"] = 2
        from .portability import relocated_settings
        return relocated_settings(self, settings)

    def save_settings(self, settings):
        from .settings_io import atomic_json
        atomic_json(self.home / "settings" / "settings.json", settings)
