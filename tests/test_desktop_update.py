import hashlib
import io
import json

import pytest

from app.core import desktop_update as updater


def test_downloads_verified_new_release(tmp_path, monkeypatch):
    data = b'instalador de prueba'
    tag = 'desktop-v3.0.1.99'
    base = f'https://github.com/vguardiafontana/smartpost-web/releases/download/{tag}/'
    release = {'tag_name': tag, 'assets': [
        {'name': name, 'browser_download_url': base + name}
        for name in ('SmartPost_Update.sha256.txt', 'SmartPost_Update.zip')]}
    checksum = hashlib.sha256(data).hexdigest() + '  SmartPost_Update.zip'
    downloads = []
    def fake_open(url):
        if url == updater.RELEASE_API:
            return io.BytesIO(json.dumps(release).encode())
        if not url.endswith('.txt'):
            downloads.append(url)
        return io.BytesIO(checksum.encode() if url.endswith('.txt') else data)
    monkeypatch.setattr(updater, '_open', fake_open)
    path = updater.download_update('3.0.1.35', tmp_path)
    assert path.read_bytes() == data
    assert updater.download_update('3.0.1.35', tmp_path) == path
    assert len(downloads) == 1
    assert updater.download_update('3.0.1.99', tmp_path) is None
    monkeypatch.setattr(updater.hashlib, 'sha256', lambda: hashlib.new('sha256', b'incorrecto'))
    with pytest.raises(ValueError, match='verificación'):
        updater.download_update('3.0.1.35', tmp_path)
    assert list(tmp_path.iterdir()) == [path]


def test_rejects_malformed_version():
    with pytest.raises(ValueError):
        updater.version_tuple('3.0.1.1; ejecutar')


def test_check_update_does_not_download_installer(monkeypatch):
    tag = 'desktop-v3.1.0.99'
    base = f'https://github.com/vguardiafontana/smartpost-web/releases/download/{tag}/'
    release = {'tag_name': tag, 'assets': [
        {'name': name, 'browser_download_url': base + name}
        for name in ('SmartPost_Update.sha256.txt', 'SmartPost_Update.zip')]}
    calls = []
    def fake_open(url):
        calls.append(url)
        return io.BytesIO(json.dumps(release).encode())
    monkeypatch.setattr(updater, '_open', fake_open)
    assert updater.check_update('3.1.0.41')['version'] == '3.1.0.99'
    assert calls == [updater.RELEASE_API]
    assert updater.check_update('3.1.0.99') is None


def test_install_activates_only_after_successful_startup(tmp_path, monkeypatch):
    import zipfile
    package = tmp_path / 'update.zip'
    release = {'version': '3.1.0.50'}
    with zipfile.ZipFile(package, 'w') as z:
        z.writestr('SmartPost.exe', b'test')
        z.writestr('_internal/desktop-version.txt', release['version'])
    monkeypatch.setattr(updater, 'download_update', lambda *_: package)
    old = '3.1.0.45'
    def check(directory):
        assert updater.active_executable(tmp_path, old) is None
        assert (directory / 'SmartPost.exe').read_bytes() == b'test'
        raise ValueError('arranque fallido')
    monkeypatch.setattr(updater, '_test_version', check)
    with pytest.raises(ValueError, match='arranque fallido'):
        updater.install_update(old, release, lambda *_: None, tmp_path)
    assert updater.active_executable(tmp_path, old) is None
    progress = []
    monkeypatch.setattr(updater, '_test_version', lambda *_: None)
    exe = updater.install_update(old, release, lambda n, _: progress.append(n), tmp_path)
    assert progress == sorted(progress) and max(progress) < 100
    assert updater.active_executable(tmp_path, old) == exe
    assert updater.active_executable(tmp_path, release['version']) is None
    assert updater.active_executable(tmp_path, '3.1.0.51') is None


def test_rejects_escape_from_update_directory(tmp_path):
    import zipfile
    package = tmp_path / 'bad.zip'
    with zipfile.ZipFile(package, 'w') as z:
        z.writestr('../SmartPost.exe', b'bad')
    with pytest.raises(ValueError, match='ruta inválida'):
        updater._unpack(package, tmp_path, lambda *_: None)
