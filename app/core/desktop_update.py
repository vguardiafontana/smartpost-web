from __future__ import annotations

import shutil
import zipfile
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
    checksum_url, package_url = assets['SmartPost_Update.sha256.txt'], assets['SmartPost_Update.zip']
    if checksum_url != prefix + 'SmartPost_Update.sha256.txt' or package_url != prefix + 'SmartPost_Update.zip':
        raise ValueError('Los archivos de actualización no pertenecen a SmartPost')
    return {'version': version, 'checksum_url': checksum_url, 'package_url': package_url}


def download_update(current_version, folder, release=None, progress=None):
    release = release or check_update(current_version)
    if not release:
        return None
    version = release['version']
    checksum_url, package_url = release['checksum_url'], release['package_url']
    with _open(checksum_url) as response:
        checksum = response.read(4096).decode('ascii').strip()
    match = re.fullmatch(r'([0-9a-fA-F]{64})\s+\*?SmartPost_Update\.zip', checksum)
    if not match:
        raise ValueError('No pude verificar la actualización')
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    expected = match.group(1).lower()
    path = folder / f'SmartPost-actualizacion-{version}-{expected[:16]}.zip'
    # Reutilizar la descarga si falló la instalación.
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
    # El archivo parcial nunca se instala.
    fd, filename = tempfile.mkstemp(prefix='SmartPost-actualizacion-', suffix='.part', dir=folder)
    staging = Path(filename)
    try:
        digest = hashlib.sha256()
        with os.fdopen(fd, 'wb') as output, _open(package_url) as response:
            length = int(getattr(response, 'headers', {}).get('Content-Length', 0) or 0)
            previous = -1
            while chunk := response.read(1024 * 1024):
                digest.update(chunk)
                output.write(chunk)
                if progress and length:
                    percent = min(70, output.tell() * 70 // length)
                    if percent != previous:
                        progress(percent, 'Descargando')
                        previous = percent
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


def install_root():
    current = Path(sys.executable).resolve().parent
    if current.parent.name == '.smartpost-updates':
        return current.parent.parent
    return current


def _version(directory):
    value = (directory / '_internal' / 'desktop-version.txt').read_text(encoding='utf-8-sig').strip()
    version_tuple(value)
    return value


def active_executable(root, current):
    """El acceso directo original siempre inicia la última versión validada."""
    updates = root / '.smartpost-updates'
    try:
        name = (updates / 'active.txt').read_text(encoding='ascii').strip()
        if not re.fullmatch(r'v\d+\.\d+\.\d+\.\d+-[a-z0-9_]+', name):
            return None
        directory = updates / name
        if directory.resolve() != directory or updates.resolve() != updates:
            return None
        version = _version(directory)
        exe = directory / 'SmartPost.exe'
        if (name.startswith('v' + version + '-') and exe.is_file()
                and version_tuple(version) > version_tuple(current)):
            return exe
    except (OSError, ValueError):
        pass
    return None


def _environment():
    return dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT='1')


def launch_version(exe):
    subprocess.Popen([str(exe)], cwd=exe.parent, env=_environment(), close_fds=True)


def _test_version(directory):
    report = directory / 'update-test.json'
    result = subprocess.run([str(directory / 'SmartPost.exe'), '--self-test', str(report)],
                            cwd=directory, env=_environment(), timeout=180, check=False)
    if result.returncode or not json.loads(report.read_text(encoding='utf8')).get('ok'):
        raise ValueError('La nueva versión no pasó la prueba de arranque.')
    report.unlink(missing_ok=True)


def _unpack(package, directory, progress):
    with zipfile.ZipFile(package) as archive:
        total = sum(entry.file_size for entry in archive.infolist())
        if not total or shutil.disk_usage(directory).free < total + 64 * 1024**2:
            raise ValueError('Falta espacio para instalar la actualización.')
        done = 0
        previous = 70
        for entry in archive.infolist():
            parts = entry.filename.split('/')
            if ('\\' in entry.filename or ':' in entry.filename or
                    any(part in ('', '.', '..') or part.endswith((' ', '.')) for part in parts)):
                raise ValueError('El paquete de actualización contiene una ruta inválida.')
            target = directory.joinpath(*parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(entry) as source, target.open('xb') as output:
                while block := source.read(1024 * 1024):
                    output.write(block)
                    done += len(block)
                    value = 70 + 25 * done // total
                    if value != previous:
                        progress(value, 'Instalando')
                        previous = value


def _discard_old_versions(updates, current):
    # Sólo versiones anteriores administradas por este cliente.
    for directory in updates.glob('v*-*'):
        try:
            if not re.fullmatch(r'v\d+\.\d+\.\d+\.\d+-[a-z0-9_]+', directory.name):
                continue
            if directory.resolve() != directory or not (directory / '.verified').is_file():
                continue
            version = _version(directory)
            if not directory.name.startswith('v' + version + '-') or version_tuple(version) >= version_tuple(current):
                continue
            if directory.name == (updates / 'active.txt').read_text(encoding='ascii').strip():
                continue
            # Windows rechaza quitar un ejecutable que todavía está en uso.
            (directory / 'SmartPost.exe').unlink()
            shutil.rmtree(directory)
        except (ValueError, OSError):
            continue


def install_update(current, release, progress, root=None):
    version = release['version']
    if version_tuple(version) <= version_tuple(current):
        raise ValueError('La versión elegida ya está instalada.')
    root = root or install_root()
    updates = root / '.smartpost-updates'
    updates.mkdir(exist_ok=True)
    if updates.resolve() != updates:
        raise ValueError('No pude validar la carpeta de actualizaciones.')
    _discard_old_versions(updates, current)
    progress(0, 'Descargando')
    package = download_update(current, updates, release, progress)
    progress(70, 'Instalando')
    directory = Path(tempfile.mkdtemp(dir=updates, prefix=f'v{version}-'))
    try:
        _unpack(package, directory, progress)
        if _version(directory) != version or not (directory / 'SmartPost.exe').is_file():
            raise ValueError('El contenido del paquete no coincide con la versión publicada.')
        progress(96, 'Comprobando el arranque')
        _test_version(directory)
        # Publicar el cambio sólo tras verificar el ejecutable nuevo.
        (directory / '.verified').touch()
        marker = directory / 'active.tmp'
        marker.write_text(directory.name, encoding='ascii')
        os.replace(marker, updates / 'active.txt')
    except BaseException:
        shutil.rmtree(directory, ignore_errors=True)
        raise
    try:
        package.unlink(missing_ok=True)
    except OSError:
        pass
    return directory / 'SmartPost.exe'
