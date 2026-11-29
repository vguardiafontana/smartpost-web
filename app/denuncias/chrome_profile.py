"""Configuración manual del perfil de Chrome reservado para denuncias."""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

from app.core.config import resolve_path


def chrome_profile_path(cfg):
    profile = resolve_path(cfg, 'denuncias_profile')
    return profile.with_name(profile.name + '_chrome')


def find_chrome():
    candidates = []
    for env in ('PROGRAMFILES', 'PROGRAMFILES(X86)', 'LOCALAPPDATA'):
        base = os.environ.get(env)
        if base:
            candidates.append(Path(base) / 'Google' / 'Chrome' / 'Application' / 'chrome.exe')
    found = shutil.which('chrome')
    if found:
        candidates.append(Path(found))
    executable = next((path for path in candidates if path.is_file()), None)
    if executable is None:
        raise RuntimeError('No encontré Google Chrome instalado. Instalalo y volvé a intentar.')
    return executable


def find_brave():
    candidates = []
    for env in ('PROGRAMFILES', 'PROGRAMFILES(X86)', 'LOCALAPPDATA'):
        base = os.environ.get(env)
        if base:
            candidates.append(Path(base) / 'BraveSoftware' / 'Brave-Browser' / 'Application' / 'brave.exe')
    found = shutil.which('brave') or shutil.which('brave-browser')
    if found:
        candidates.append(Path(found))
    executable = next((path for path in candidates if path.is_file()), None)
    if executable is None:
        raise RuntimeError('No encontré Brave. Revisá que esté instalado y volvé a intentar.')
    return executable


def open_personal_brave(url):
    subprocess.Popen([str(find_brave()), url])


def open_chrome_setup(cfg):
    executable = find_chrome()
    profile = chrome_profile_path(cfg)
    profile.mkdir(parents=True, exist_ok=True)
    subprocess.Popen([str(executable), f'--user-data-dir={profile}', '--new-window', 'https://accounts.google.com/'])
