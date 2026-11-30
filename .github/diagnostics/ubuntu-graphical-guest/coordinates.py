"""Measure the browser edition from the actual signed guest's read-only Snap."""
import dataclasses, hashlib, json, os, pathlib, subprocess, sys
work=pathlib.Path.cwd()
sys.path.insert(0,str(work))
from branespace.app.runtime.web_shell.runtime_support import current_host
from tools.web_shell_browser_support.firefox import capture_firefox_runtime_coordinates
print("NATIVE_RUNTIME_HOST",json.dumps(dataclasses.asdict(current_host()),default=str),flush=True)
p=pathlib.Path('/snap/firefox/current').resolve(strict=True)
browser=(p/'usr/lib/firefox/firefox').resolve(strict=True)
drivers=sorted(x for x in p.rglob('geckodriver') if x.is_file() and os.access(x,os.X_OK) and x.open('rb').read(4)==b'\x7fELF')
print("NATIVE_SNAP_ELFS",str(browser),[str(x) for x in drivers],flush=True)
if not drivers: raise RuntimeError('Firefox Snap did not ship a canonical driver ELF')
driver=drivers[0].resolve(strict=True)
try:
    row=capture_firefox_runtime_coordinates(browser,driver,timeout_seconds=18)
except Exception as error:
    print("NATIVE_FIREFOX_OWNER_TUPLE_UNAVAILABLE",type(error).__name__,str(error)[:280],flush=True)
    for x in (browser,driver,browser.parent/'application.ini'):
        with x.open("rb") as inp:print("OBSERVED_GUEST_FILE",str(x),hashlib.file_digest(inp,"sha256").hexdigest(),flush=True)
else:print("NATIVE_FIREFOX_OWNER_TUPLE",json.dumps(row.manifest_identity()),flush=True)

p=pathlib.Path('/opt/ubuntu-browser-research')
browser=(p/'firefox/firefox').resolve(strict=True)
driver=(p/'geckodriver').resolve(strict=True)
row=capture_firefox_runtime_coordinates(browser,driver,timeout_seconds=25)
print("MOZILLA_NATIVE_OWNER_TUPLE",json.dumps(row.manifest_identity()),flush=True)
print("MOZILLA_NATIVE_CANONICAL_FILES",str(browser),str(driver),str(browser.parent/'application.ini'),flush=True)
