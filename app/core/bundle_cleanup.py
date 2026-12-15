"""Retire only obsolete components owned by a completed Windows installation."""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path


_BROWSER = re.compile(r'(?:chromium|chromium_headless_shell|ffmpeg|winldd)-[0-9]+\Z')


def _owned_path(path: Path, parent: Path) -> bool:
    # Do not follow junctions or symbolic links out of the installation.
    try:
        return (path.parent == parent and path.resolve() == path
                and not path.is_symlink() and not getattr(path, 'is_junction', lambda: False)())
    except OSError:
        return False


def clean_old_components(install_root: Path) -> list[str]:
    root = install_root.resolve()
    internal = root / '_internal'
    browsers = internal / 'playwright-browsers'
    if (not (root / 'SmartPost.exe').is_file() or not _owned_path(internal, root)
            or not _owned_path(browsers, internal)):
        return []
    manifest = browsers / 'browser-components.json'
    try:
        current = json.loads(manifest.read_text(encoding='utf-8'))
        if (not isinstance(current, list) or not current or
                any(not isinstance(name, str) or not _BROWSER.fullmatch(name) for name in current) or
                not any(name.startswith('chromium-') for name in current) or
                not all((browsers / name).is_dir() and _owned_path(browsers / name, browsers) for name in current)):
            return []
        if not (internal / 'playwright' / 'driver' / 'node.exe').is_file():
            return []
    except (OSError, ValueError):
        return []
    removed = []
    for folder in browsers.iterdir():
        if (folder.name not in current and _BROWSER.fullmatch(folder.name) and folder.is_dir()
                and _owned_path(folder, browsers)):
            try:
                shutil.rmtree(folder)
                removed.append(folder.name)
            except OSError:
                # Files held by another process can be retired next update.
                pass
    bridge = internal / 'whatsapp_bridge'
    obsolete_node = bridge / 'node.exe'
    if _owned_path(bridge, internal) and _owned_path(obsolete_node, bridge):
        try:
            if obsolete_node.is_file():
                obsolete_node.unlink()
                removed.append('whatsapp_bridge/node.exe')
        except OSError:
            pass
    return removed
