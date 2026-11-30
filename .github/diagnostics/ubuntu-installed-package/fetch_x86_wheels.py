'''Fetch only the preselected R&D wheels; refuse substituted bytes and changed destinations.'''
import concurrent.futures, hashlib, json, re, sys, urllib.parse, urllib.request
from pathlib import Path
manifest=Path(sys.argv[1]).resolve(strict=True)
out=Path(sys.argv[2]).resolve()
out.mkdir(mode=0o700,exist_ok=True)
selection=json.loads(manifest.read_text())
assert len(selection)==25
def fetch(pair):
    name, item=pair
    assert Path(name).name==name and name.endswith('.whl') and re.fullmatch('[0-9a-f]{64}',item['sha256'])
    url=urllib.parse.urlsplit(item['url'])
    assert url.scheme=='https' and url.hostname=='files.pythonhosted.org' and url.path.endswith('/'+name)
    dest=out/name
    if dest.exists():
        assert dest.is_file() and not dest.is_symlink() and hashlib.file_digest(dest.open('rb'),'sha256').hexdigest()==item['sha256']
        return
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(item['url'],timeout=60) as response:
        assert response.geturl()==item['url']
        raw=response.read(item['bytes']+1)
    assert len(raw)==item['bytes'] and hashlib.sha256(raw).hexdigest()==item['sha256'],name
    with dest.open('xb') as stream: stream.write(raw)
with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
    tuple(pool.map(fetch,selection.items()))
print('verified',len(selection),'pinned upstream wheel bytes')

