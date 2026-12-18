"""Empaqueta la misma distribución validada y prueba la instalación en paralelo."""
import hashlib
import os
import sys
import tempfile
import zipfile
from pathlib import Path

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root))
from app.core import desktop_update

bundle = root / 'dist' / 'SmartPost'
package = root / 'dist-installer' / 'SmartPost_Update.zip'
with zipfile.ZipFile(package, 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=5) as archive:
    for path in bundle.rglob('*'):
        if path.is_file():
            archive.write(path, path.relative_to(bundle).as_posix())
    archive.write(root / 'docs' / 'INSTRUCTIVO_USUARIO.pdf', 'docs/INSTRUCTIVO_USUARIO.pdf')

with package.open('rb') as source:
    digest = hashlib.file_digest(source, 'sha256').hexdigest()
checksum = package.with_suffix('.sha256.txt')
checksum.write_text(f'{digest}  {package.name}\n', encoding='ascii', newline='\n')
release = {'version': os.environ['DESKTOP_VERSION'], 'package_url': package.as_uri(),
           'checksum_url': checksum.as_uri()}
with tempfile.TemporaryDirectory() as tmp:
    destination = Path(tmp).resolve()
    exe = desktop_update.install_update('0.0.0.0', release, lambda *_: None, destination)
    assert desktop_update.active_executable(destination, '0.0.0.0') == exe
