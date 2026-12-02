"""Fetch only pinned public SHA-256 objects for the networkless CentOS guest."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from urllib.parse import unquote, urlsplit

seed = Path(sys.argv[1])
for subdir in ('vendor', 'project'):
    (seed / subdir).mkdir(mode=0o755)


def fetch(item):
    url, size, digest, path = item
    assert url.startswith('https://') and size > 0 and not path.exists()
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(['curl', '--silent', '--show-error', '--fail', '--location', '--retry', '2',
                    '--proto', '=https', '--proto-redir', '=https', '--max-time', '180',
                    '--output', path, url], check=True)
    assert path.is_file() and path.stat().st_size == size
    value = sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            value.update(chunk)
    assert value.hexdigest() == digest


tasks = []
for url, size, digest in json.loads(Path(__file__).with_name('centos.json').read_text()):
    parts = urlsplit(url)
    assert parts.hostname == 'mirror.stream.centos.org' and not parts.query and not parts.fragment
    name = unquote(parts.path.split('/')[-1]); assert '/' not in name and name.endswith('.rpm')
    tasks.append((url, size, digest, seed / 'vendor' / name))
base = 'https://branespace.ai/downloads/linux/production/'
for relative, size, digest in json.loads(Path(__file__).with_name('published.json').read_text()):
    assert relative == 'application-key.asc' or relative.startswith('dnf/centos/10/x86_64/')
    assert '..' not in relative and relative.count('/') <= 6
    tasks.append((base + relative, size, digest, seed / 'project' / relative))
assert len(tasks) == 357
with ThreadPoolExecutor(12) as executor:
    list(executor.map(fetch, tasks))
print('Verified', len(tasks), 'public objects', flush=True)
