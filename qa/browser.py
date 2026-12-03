"""Deliver one fresh local handoff to the distro's real Firefox without logging it."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from urllib.parse import urlsplit

assert os.geteuid() == 17701 and set(os.listdir('/sys/class/net')) == {'lo'}
assert len(sys.argv) == 2 and len(sys.argv[1]) < 8192
url = urlsplit(sys.argv[1])
assert url.scheme == 'http' and url.hostname == '127.0.0.1' and not url.username and not url.password
assert url.port and url.fragment
state = Path.home() / 'timing-browser'
state.mkdir(mode=0o700)
profile = state / 'profile'
profile.mkdir(mode=0o700)
with (state / 'launch.json').open('x') as out:
    child = subprocess.Popen(['/usr/bin/firefox', '--headless', '--no-remote', '--profile', str(profile), sys.argv[1]],
                             env={**os.environ, 'MOZ_HEADLESS':'1'}, stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    json.dump({'pid':child.pid, 'monotonic':time.monotonic()}, out)
