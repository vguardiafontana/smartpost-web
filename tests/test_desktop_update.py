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
        for name in ('SHA256SUMS.txt', 'SmartPost_Instalador.exe')]}
    checksum = hashlib.sha256(data).hexdigest() + '  SmartPost_Instalador.exe'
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


def test_installer_runs_after_exit_and_announces_verified_success(monkeypatch):
    import base64
    from unittest.mock import Mock
    launch = Mock()
    monkeypatch.setattr(updater.subprocess, 'Popen', launch)
    monkeypatch.setattr(updater.sys, 'executable', r'C:\SmartPost\SmartPost.exe')
    updater.install_after_exit('SmartPost-actualizacion-3.0.1.99-0123456789abcdef.exe')
    args = launch.call_args.args[0]
    script = base64.b64decode(args[-1]).decode('utf-16le')
    assert script.index('Wait-Process') < script.index('Start-Process')
    assert "'/SILENT'" in script and "'/VERYSILENT'" not in script
    assert script.index('if ($p.ExitCode -ne 0)') < script.index('Actualización instalada correctamente')
    assert '3.0.1.99' in script
    assert script.count('Start-Process -FilePath') == 1
    assert 'catch' in script and 'MessageBox' in script


def test_check_update_does_not_download_installer(monkeypatch):
    tag = 'desktop-v3.1.0.99'
    base = f'https://github.com/vguardiafontana/smartpost-web/releases/download/{tag}/'
    release = {'tag_name': tag, 'assets': [
        {'name': name, 'browser_download_url': base + name}
        for name in ('SHA256SUMS.txt', 'SmartPost_Instalador.exe')]}
    calls = []
    def fake_open(url):
        calls.append(url)
        return io.BytesIO(json.dumps(release).encode())
    monkeypatch.setattr(updater, '_open', fake_open)
    assert updater.check_update('3.1.0.41')['version'] == '3.1.0.99'
    assert calls == [updater.RELEASE_API]
    assert updater.check_update('3.1.0.99') is None


def test_invalid_installer_name_cannot_be_started(monkeypatch):
    from unittest.mock import Mock
    launch = Mock()
    monkeypatch.setattr(updater.subprocess, 'Popen', launch)
    with pytest.raises(ValueError):
        updater.install_after_exit('archivo-desconocido.exe')
    launch.assert_not_called()
