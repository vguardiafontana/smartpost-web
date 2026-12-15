import json

from app.core.bundle_cleanup import clean_old_components


def test_cleanup_only_retires_owned_obsolete_browsers(tmp_path):
    install = tmp_path / 'install'
    browsers = install / '_internal/playwright-browsers'
    browsers.mkdir(parents=True)
    (install / 'SmartPost.exe').touch()
    for name in ('chromium-1259', 'ffmpeg-1013', 'chromium-1255', 'chromium_headless_shell-1255', 'custom'):
        (browsers / name).mkdir()
        (browsers / name / 'file').write_text('test')
    (browsers / 'browser-components.json').write_text(json.dumps(['chromium-1259', 'ffmpeg-1013']))
    node = install / '_internal/playwright/driver/node.exe'
    node.parent.mkdir(parents=True)
    node.touch()
    bridge_node = install / '_internal/whatsapp_bridge/node.exe'
    bridge_node.parent.mkdir(parents=True)
    bridge_node.touch()
    profile = tmp_path / 'user/whatsapp/auth.sqlite3'
    profile.parent.mkdir(parents=True)
    profile.write_bytes(b'profile')
    assert set(clean_old_components(install)) == {'chromium-1255', 'chromium_headless_shell-1255', 'whatsapp_bridge/node.exe'}
    assert node.is_file() and profile.read_bytes() == b'profile'
    assert (browsers / 'chromium-1259/file').is_file()
    assert (browsers / 'custom/file').is_file()
    assert clean_old_components(install) == []


def test_cleanup_does_nothing_when_manifest_is_missing_or_invalid(tmp_path):
    install = tmp_path / 'install'
    browsers = install / '_internal/playwright-browsers'
    old = browsers / 'chromium-1'
    old.mkdir(parents=True)
    (install / 'SmartPost.exe').touch()
    assert clean_old_components(install) == [] and old.is_dir()
    (browsers / 'browser-components.json').write_text('["../user"]')
    assert clean_old_components(install) == [] and old.is_dir()
