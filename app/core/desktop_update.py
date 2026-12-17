from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.request import Request, urlopen

from app.core.runtime_paths import resource_path

RELEASE_API = 'https://api.github.com/repos/vguardiafontana/smartpost-web/releases/latest'


def version_tuple(value):
    if not re.fullmatch(r'\d+\.\d+\.\d+\.\d+', value):
        raise ValueError('Versión de actualización inválida')
    return tuple(map(int, value.split('.')))


def _open(url):
    return urlopen(Request(url, headers={'User-Agent': 'SmartPost-Desktop', 'Accept': 'application/vnd.github+json'}), timeout=30)


def check_update(current_version):
    """Return metadata for a newer published release."""
    with _open(RELEASE_API) as response:
        release = json.load(response)
    tag = release.get('tag_name', '')
    if not tag.startswith('desktop-v'):
        raise ValueError('La versión publicada no es válida')
    version = tag[len('desktop-v'):]
    if version_tuple(version) <= version_tuple(current_version):
        return None
    assets = {item['name']: item['browser_download_url'] for item in release['assets']}
    prefix = f'https://github.com/vguardiafontana/smartpost-web/releases/download/{tag}/'
    checksum_url, installer_url = assets['SHA256SUMS.txt'], assets['SmartPost_Instalador.exe']
    if not checksum_url.startswith(prefix) or not installer_url.startswith(prefix):
        raise ValueError('Los archivos de actualización no pertenecen a SmartPost')
    return {'version': version, 'checksum_url': checksum_url, 'installer_url': installer_url}


def download_update(current_version, folder, release=None):
    release = release or check_update(current_version)
    if not release:
        return None
    version = release['version']
    checksum_url, installer_url = release['checksum_url'], release['installer_url']
    with _open(checksum_url) as response:
        checksum = response.read(4096).decode('ascii').strip()
    match = re.fullmatch(r'([0-9a-fA-F]{64})\s+\*?SmartPost_Instalador\.exe', checksum)
    if not match:
        raise ValueError('No pude verificar la actualización')
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    expected = match.group(1).lower()
    path = folder / f'SmartPost-actualizacion-{version}-{expected[:16]}.exe'
    # Reuse a verified installer if SmartPost restarted before applying it.
    try:
        if not path.is_symlink() and path.is_file():
            digest = hashlib.sha256()
            with path.open('rb') as cached:
                while chunk := cached.read(1024 * 1024):
                    digest.update(chunk)
            if digest.hexdigest() == expected:
                return path
    except OSError:
        pass
    # The temporary file is private to this download and never executed.
    fd, filename = tempfile.mkstemp(prefix='SmartPost-actualizacion-', suffix='.part', dir=folder)
    staging = Path(filename)
    try:
        digest = hashlib.sha256()
        with os.fdopen(fd, 'wb') as output, _open(installer_url) as response:
            while chunk := response.read(1024 * 1024):
                digest.update(chunk)
                output.write(chunk)
        if digest.hexdigest().lower() != expected:
            raise ValueError('La actualización descargada no pasó la verificación')
        os.replace(staging, path)
    except BaseException:
        staging.unlink(missing_ok=True)
        raise
    return path


def installed_version():
    if sys.platform != 'win32' or not getattr(sys, 'frozen', False):
        return None
    try:
        version = resource_path('desktop-version.txt').read_text(encoding='utf-8').strip()
        version_tuple(version)
        return version
    except (OSError, ValueError):
        return None


def install_after_exit(installer):
    """Run the verified installer after this process exits and report the outcome."""
    def quote(value):
        return "'" + str(value).replace("'", "''") + "'"
    match = re.fullmatch(r'SmartPost-actualizacion-(\d+\.\d+\.\d+\.\d+)-[0-9a-f]{16}\.exe', Path(installer).name)
    if not match:
        raise ValueError('El archivo de actualización no es válido')
    expected_version = match.group(1)
    destination = str(Path(sys.executable).resolve().parent)
    error_log = str(Path(tempfile.gettempdir()) / 'SmartPost-actualizacion-error.txt')
    script = ("$ErrorActionPreference = 'Stop'; try { "
              f"Wait-Process -Id {os.getpid()} -ErrorAction SilentlyContinue; "
              f"$p = Start-Process -FilePath {quote(installer)} -ArgumentList "
              f"@('/SILENT','/SUPPRESSMSGBOXES','/NORESTART','/SP-',"
              f"('/DIR=' + [char]34 + {quote(destination)} + [char]34)) -Wait -PassThru; "
              "if ($p.ExitCode -ne 0) { throw ('Instalador: código ' + $p.ExitCode) }; "
              f"$versionFile = Join-Path {quote(destination)} '_internal\\desktop-version.txt'; "
              "$installed = (Get-Content -LiteralPath $versionFile -Raw).Trim(); "
              f"if ($installed -ne {quote(expected_version)}) {{ throw 'La versión instalada no coincide con la actualización descargada' }}; "
              "Add-Type -AssemblyName PresentationFramework; "
              "[void][System.Windows.MessageBox]::Show('Actualización instalada correctamente. Ya podés abrir SmartPost.', 'SmartPost'); "
              f"Remove-Item -LiteralPath {quote(installer)} -Force -ErrorAction SilentlyContinue; "
              f"}} catch {{ $_ | Out-String | Set-Content -LiteralPath {quote(error_log)} -Encoding UTF8; Add-Type -AssemblyName PresentationFramework; "
              "[System.Windows.MessageBox]::Show('No pude instalar la actualización de SmartPost. Descargá el instalador desde GitHub.'); }")
    encoded = base64.b64encode(script.encode('utf-16le')).decode('ascii')
    subprocess.Popen(['powershell.exe', '-NoProfile', '-NonInteractive', '-EncodedCommand', encoded],
                     creationflags=subprocess.CREATE_NO_WINDOW | subprocess.DETACHED_PROCESS,
                     close_fds=True)
