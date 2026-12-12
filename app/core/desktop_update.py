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


def download_update(current_version, folder):
    """Download a newer published release and verify its published checksum."""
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
    with _open(checksum_url) as response:
        checksum = response.read(4096).decode('ascii').strip()
    match = re.fullmatch(r'([0-9a-fA-F]{64})\s+\*?SmartPost_Instalador\.exe', checksum)
    if not match:
        raise ValueError('No pude verificar la actualización')
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    # Unique staging file avoids interfering with another running instance.
    fd, filename = tempfile.mkstemp(prefix='SmartPost-actualizacion-', suffix='.exe', dir=folder)
    path = Path(filename)
    try:
        digest = hashlib.sha256()
        with os.fdopen(fd, 'wb') as output, _open(installer_url) as response:
            while chunk := response.read(1024 * 1024):
                digest.update(chunk)
                output.write(chunk)
        if digest.hexdigest().lower() != match.group(1).lower():
            raise ValueError('La actualización descargada no pasó la verificación')
    except BaseException:
        path.unlink(missing_ok=True)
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
    """Run the verified installer after this process exits, without a console."""
    def quote(value):
        return "'" + str(value).replace("'", "''") + "'"
    destination = str(Path(sys.executable).resolve().parent)
    script = (f"Wait-Process -Id {os.getpid()} -ErrorAction SilentlyContinue; "
              f"$p = Start-Process -FilePath {quote(installer)} -ArgumentList "
              f"@('/VERYSILENT','/SUPPRESSMSGBOXES','/NORESTART','/SP-',"
              f"('/DIR=' + [char]34 + {quote(destination)} + [char]34)) -Wait -PassThru; "
              "if ($p.ExitCode -ne 0) { Add-Type -AssemblyName PresentationFramework; "
              "[System.Windows.MessageBox]::Show('No pude instalar la actualización de SmartPost. Descargá el instalador desde GitHub.') }")
    encoded = base64.b64encode(script.encode('utf-16le')).decode('ascii')
    subprocess.Popen(['powershell.exe', '-NoProfile', '-NonInteractive', '-EncodedCommand', encoded],
                     creationflags=subprocess.CREATE_NO_WINDOW | subprocess.DETACHED_PROCESS,
                     close_fds=True)
