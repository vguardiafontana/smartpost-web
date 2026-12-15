"""Preferencias portables y arranque aislado de un piloto de SmartPost."""
from __future__ import annotations

from copy import deepcopy
import json
import os
from pathlib import Path
import shutil
from tempfile import NamedTemporaryFile, TemporaryDirectory

import yaml

from app.core.config import _deep_merge, validate_config, migrate_builtin_rules
from app.core.runtime_paths import resource_path

SEED_FILENAME = "SmartPost_Configuracion.json"

SELLER = {key: None for key in (
    "seller", "enabled", "cliente_id", "expected_empresa", "expected_empresa_contains",
    "search_terms", "aliases", "whatsapp_group", "date_mode", "report_days", "require_exact_client",
)}
PORTABLE = {
    "app": {"archive_raw": None, "raw_retention_days": None, "keep_failed_workdir": None, "first_run_complete": None},
    "sellers": [SELLER],
    "desktop_report_seller_overrides": [{"base": None, "changes": SELLER, "unset": None, "removed": None}],
    "whatsapp": {"headless": None, "auto_send": None, "company_chat_list": None, "attachment_caption": None},
    "visitas": {
        "enabled": None, "whatsapp_group": None, "whatsapp_message": None, "filename": None,
        "estados": [{"id": None, "name": None}],
    },
    "denuncias": {
        "enabled": None, "whatsapp_group": None, "default_time": None,
        "seller_message_singular": None, "seller_message_plural": None,
        "seller_groups": [{"seller": None, "whatsapp_group": None}],
    },
    "reportes": {
        "create_zip": None, "cache_enabled": None, "saturday_sellers": None,
        "safety": {key: None for key in (
            "block_conflicting_duplicates", "block_missing_critical_columns", "block_formula_errors",
            "block_structure_mismatch", "block_unknown_service", "block_ambiguous_state",
        )},
    },
}

# Las rutas y sesiones se asignan en la PC que recibe la configuración.
LOCAL_PATHS = {"epresis_profile": "runtime/profiles/epresis",
               "whatsapp_profile": "runtime/profiles/whatsapp",
               "whatsapp_baileys_profile": "runtime/profiles/whatsapp-baileys",
               "denuncias_profile": "runtime/profiles/denuncias"}


def _restrict(value, schema):
    if isinstance(schema, dict):
        if not isinstance(value, dict):
            raise ValueError("La configuración tiene una sección inválida.")
        return {key: _restrict(value[key], subtype) for key, subtype in schema.items() if key in value}
    if isinstance(schema, list):
        if not isinstance(value, list):
            raise ValueError("La configuración tiene una lista inválida.")
        return [_restrict(item, schema[0]) for item in value]
    if value is None or type(value) in (str, bool, int, float):
        return value
    if isinstance(value, list) and all(type(item) in (str, bool, int, float) for item in value):
        return list(value)
    raise ValueError("La configuración tiene un valor inválido.")


def _read_yaml(path):
    with path.open(encoding="utf-8") as handle:
        value = yaml.safe_load(handle)
    if not isinstance(value, dict):
        raise ValueError("No pude leer la configuración de SmartPost.")
    return value


def _save_text(path, contents):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n", dir=path.parent, delete=False) as temp:
        temp.write(contents)
    try:
        os.replace(temp.name, path)
    finally:
        Path(temp.name).unlink(missing_ok=True)


def export_settings(cfg, target):
    data = _restrict(cfg, PORTABLE)
    _save_text(target, json.dumps({"format": "smartpost-settings", "version": 1, "settings": data},
                                  ensure_ascii=False, indent=2) + "\n")


def seed_install(source, data_dir):
    destination = data_dir / "config.yaml"
    if destination.exists():
        return False
    if source.stat().st_size > 2_000_000:
        raise ValueError("El archivo de configuración es demasiado grande.")
    envelope = json.loads(source.read_text(encoding="utf-8-sig"))
    if (not isinstance(envelope, dict) or envelope.get("format") != "smartpost-settings"
            or envelope.get("version") != 1):
        raise ValueError("El archivo no es una configuración de SmartPost.")
    defaults = _read_yaml(resource_path("config.default.yaml"))
    cfg = _deep_merge(defaults, _restrict(envelope.get("settings"), PORTABLE))
    validate_config(cfg)
    _save_text(destination, yaml.safe_dump(cfg, allow_unicode=True, sort_keys=False))
    return True


def _pilot_preferences(defaults, current, original):
    """Conserva las preferencias ya modificadas en el piloto."""
    if not isinstance(current, dict) or not isinstance(defaults, dict):
        return deepcopy(original if current == defaults else current)
    if not isinstance(original, dict):
        return deepcopy(current if current != defaults else original)
    combined = deepcopy(original)
    for key, value in current.items():
        if key in defaults and key in original:
            combined[key] = _pilot_preferences(defaults[key], value, original[key])
        elif key not in defaults or key not in original:
            combined[key] = deepcopy(value)
    return combined


def _copy_profile(source, target):
    if not source.is_dir() or (target.exists() and any(target.iterdir())):
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    ignore = shutil.ignore_patterns("Singleton*", "DevToolsActivePort", "LOCK", "Cache",
                                    "Code Cache", "GPUCache", "ShaderCache", "DawnGraphiteCache")
    with TemporaryDirectory(prefix="perfil-", dir=target.parent) as staging:
        copied = Path(staging) / "perfil"
        shutil.copytree(source, copied, ignore=ignore)
        if target.is_dir():
            target.rmdir()
        copied.rename(target)


def seed_pilot(source_dir, pilot_dir):
    source_dir, pilot_dir = source_dir.resolve(), pilot_dir.resolve()
    marker = pilot_dir / ".configuracion-heredada-v1"
    original_path = source_dir / "config.yaml"
    if marker.exists() or source_dir == pilot_dir or not original_path.is_file():
        return False
    defaults = _read_yaml(resource_path("config.default.yaml"))
    original = _deep_merge(defaults, _read_yaml(original_path))
    migrate_builtin_rules(original, defaults)
    target = pilot_dir / "config.yaml"
    cfg = deepcopy(original)
    if target.is_file():
        current = _read_yaml(target)
        migrate_builtin_rules(current, defaults)
        cfg = _pilot_preferences(defaults, current, original)
    # Aun si el usuario eligió rutas absolutas, el piloto escribe en sus propias carpetas.
    cfg["paths"] = deepcopy(defaults["paths"])
    cfg["paths"].update(LOCAL_PATHS)
    validate_config(cfg)
    _save_text(target, yaml.safe_dump(cfg, allow_unicode=True, sort_keys=False))
    epresis = Path(original["paths"]["epresis_profile"])
    _copy_profile((source_dir / epresis).resolve(), pilot_dir / LOCAL_PATHS["epresis_profile"])
    _save_text(marker, "1\n")
    return True
