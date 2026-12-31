"""Locate a source checkout or a portable desktop bundle."""
import os
import sys
from pathlib import Path


def application_dir():
    if getattr(sys, 'frozen', False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[2]


def runtime_home():
    override = os.environ.get('BOYO_LOCAL') or os.environ.get('LIUJI_LOCAL')
    if override:
        return Path(override)
    app = application_dir()
    return (app if getattr(sys, 'frozen', False) else app.parent) / 'local'
