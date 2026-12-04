"""Check out the exact native resource compiler inputs for the build 8 launchers."""
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tarfile

ROOT = 'tools/web_shell/windows/'
SELECTION = {
    'x64': ('6fabc5250f069c12a49d16cd89ceee50543d57e9', 'abcde76f1d9cbebe3b3e5b3e86df0098e7ca0cfe478dd8913033e1a680375b50'),
    'arm64': ('85c068bb84abb391c856ca128e29d540f9fa7db9', '89a7e26b8765870b12960347d5b413d92e386b2d758a58bb08ad7780f36f3b96'),
}


def stage(repository, revision, arch, destination):
    if subprocess.check_output(['git', '-C', repository, 'rev-parse', 'HEAD'], text=True).strip() != revision:
        raise ValueError('Different source revision')
    names = ['custody', 'installation', 'launchers', 'removal', 'preparation/installer.ps1']
    archive = subprocess.check_output(['git', '-C', repository, 'archive', '--format=tar', revision, '--', *[ROOT + n for n in names]])
    destination.mkdir()
    tracked = []
    with tarfile.open(fileobj=io.BytesIO(archive)) as bundle:
        for item in bundle:
            if item.isdir() or item.name.endswith('/README.md'):
                continue
            relative = item.name.removeprefix(ROOT)
            if relative == item.name or not item.isfile() or '..' in Path(relative).parts:
                raise ValueError('Unexpected compiler input')
            target = destination / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            data = bundle.extractfile(item).read()
            if target.suffix.lower() in {'.c', '.h', '.manifest', '.ps1', '.rc'}:
                data = data.replace(b'\r\n', b'\n')
            target.write_bytes(data)
            tracked.append(relative)
    if arch == 'arm64':
        patch = subprocess.check_output(['git', '-C', repository, 'show', revision + ':' + ROOT + 'arm64/native.patch'])
        subprocess.run(['git', 'apply', '--no-index', '--whitespace=error', '-'], cwd=destination, input=patch, check=True)
    if len(tracked) != len(set(tracked)) or 'launchers/Branespace.ico' not in tracked:
        raise ValueError('Missing or duplicated resource')
    return {name: hashlib.sha256((destination / name).read_bytes()).hexdigest() for name in sorted(tracked)}


def fingerprint(files):
    return hashlib.sha256(json.dumps(files, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


if __name__ == '__main__':
    repo, commit, arch, path, output = sys.argv[1:]
    files = stage(Path(repo).resolve(), commit, arch, Path(path))
    actual = fingerprint(files)
    if (commit, actual) != SELECTION[arch]:
        raise SystemExit('Exact source inventory differs')
    result = {'source': commit, 'architecture': arch, 'sha256': actual, 'files': files}
    with (Path(output) / 'inputs.json').open('x', encoding='utf-8') as stream:
        json.dump(result, stream, sort_keys=True, indent=2)
