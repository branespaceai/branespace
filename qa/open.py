"""Measure the first installed Open and one local Firefox registration on Personal SQLite."""
import json
import os
import re
from pathlib import Path
import signal
import sqlite3
import subprocess
import sys
import time
import uuid

from branespace.app.runtime.desktop import application, selection
from branespace.app.runtime.storage_setup.operations import StorageSetupOwner


class NoCredential:
    def __getattr__(self, _):
        raise AssertionError('A Personal SQLite workspace requested credentials')


def dispatch(owner, name, args):
    assert owner.dispatch(name, args)['operation']['state'] == 'running'
    owner._thread.join(90)
    assert not owner._thread.is_alive()
    value = owner.inspect()
    assert value['operation']['state'] == 'completed'
    return value


def registered(db):
    with sqlite3.connect(db.as_uri() + '?mode=ro', uri=True, timeout=1) as conn:
        return conn.execute('select count(*) from events where event_type=?',
                            ('kernel.local_shell_browser_binding.registered.v1',)).fetchone()[0]


def main():
    assert os.geteuid() == os.getuid() == 17701 and Path.home() == Path('/home/braneqa')
    assert set(os.listdir('/sys/class/net')) == {'lo'}
    credential = {line.partition(':')[0]: line.partition(':')[2].strip() for line in Path('/proc/self/status').read_text().splitlines()}
    assert all(int(credential[name], 16) == 0 for name in ('CapEff', 'CapPrm', 'CapAmb'))
    assert not os.getgroups()
    resources, home = Path('/opt/branespace'), Path.home() / '.branespace'
    assert not home.exists()
    phases = Path.home() / 'timing-phases'
    def phase(value):
        with phases.open('a', encoding='ascii') as out:
            out.write(value + '\n')
    phase('blank')
    owner = StorageSetupOwner(home, generation_id=str(uuid.uuid4()), owned_vault=NoCredential())
    try:
        before = owner.inspect()
        assert before['state'] == 'blank'
        phase('catalog-checked')
        role, = (r for r in before['profiles'] if r['is_default'] and r['id'] == 'personal-core.v1')
        review = dispatch(owner, 'prepare', {'profile':role['id'], 'provider_id':role['provider_id'],
                         'artifact_digest':role['artifact_digest'], 'destination':None})['intent']
        phase('prepared')
        assert dispatch(owner, 'create', {'intent_id':review['intent_id'], 'expected_revision':review['revision'],
                                          'passwords':{}})['state'] == 'personal_ready'
        phase('personal-ready')
    finally:
        owner.close()
    cli = '/usr/bin/branespace'
    flags = ['--home', str(home), '--plugin-source-root', str(resources / 'plugins')]
    subprocess.run([cli, 'agent-sessions', 'create', '--idempotency-key', 'public-ubuntu-resolute-desktop', *flags],
                   capture_output=True, check=True, timeout=100)
    def sessions():
        return subprocess.run([cli,'agent-sessions','list',*flags],capture_output=True,check=True,timeout=100).stdout
    prior = sessions()
    phase('sample-ready')
    assert prior.splitlines()[0] == b'returned_count: 1'
    db = home / 'data/branespace.sqlite3'
    assert registered(db) == 0
    paths = selection.paths_for(home)
    assert application.running_origin(paths) is None
    args = ['--resources', str(resources), '--home', str(home)]
    env = {**os.environ, 'BROWSER': sys.executable + ' -I -B /mnt/braneq/browser.py %s'}
    cpu_vendors = set(re.findall(r'^vendor_id\s*:\s*(\w+)$', Path('/proc/cpuinfo').read_text(), re.M))
    assert len(cpu_vendors) == 1
    result = {'schema':1, 'cpuVendor':cpu_vendors.pop(), 'source':'f8582a1f09c04dd92934c11dde187de6f188caef', 'uid':17701,
              'kernel':os.uname().release, 'cpu':os.uname().machine, 'networkInterfaces':1,
              'openSeconds':None, 'openReason': 'unknown', 'stopSeconds':None, 'readySeconds':None, 'browserLaunchSeconds':None, 'registrationSeconds':None,
              'pairingIssued':False, 'registrations':0, 'stopped':False, 'conversationPreserved':False}
    launch = Path.home() / 'timing-browser/launch.json'
    output = Path.home() / 'timing-result.json'
    phase('open-requested')
    started = time.monotonic()
    proc = subprocess.Popen([cli,'shell','desktop','open',*args], stdin=subprocess.DEVNULL, env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    try:
        while proc.poll() is None and time.monotonic() - started < 145:
            if result['readySeconds'] is None and application.running_origin(paths) is not None:
                result['readySeconds'] = round(time.monotonic() - started, 3)
            if result['browserLaunchSeconds'] is None and launch.is_file() and launch.stat().st_size:
                result['browserLaunchSeconds'] = round(json.loads(launch.read_bytes())['monotonic'] - started, 3)
            metadata = home / 'config/installed-runtime.json'
            if metadata.is_file():
                result['pairingIssued'] = json.loads(metadata.read_bytes())['initial_pairing_issued'] is True
            count = registered(db)
            assert count in (0,1)
            if count and result['registrationSeconds'] is None:
                result.update(registrationSeconds=round(time.monotonic() - started,3), registrations=count)
            if all(result[name] is not None for name in ('readySeconds','browserLaunchSeconds','registrationSeconds')) and result['pairingIssued']:
                break
            time.sleep(.15)
        if application.running_origin(paths) is not None:
            stop_started = time.monotonic()
            phase('stop-requested')
            stopped = subprocess.run([cli,'shell','desktop','stop',*args],stdin=subprocess.DEVNULL,
                                     capture_output=True,timeout=90,env=env)
            result['stopSeconds'] = round(time.monotonic() - stop_started, 3)
            result['stopped'] = stopped.returncode == 0 and json.loads(stopped.stdout)['state'] == 'stopped'
        if proc.poll() is None and not result['stopped']:
            proc.terminate()
        data, _ = proc.communicate(timeout=40)
        result['openSeconds'] = round(time.monotonic() - started, 3)
        result['openExit'] = proc.returncode
        try:
            reply = json.loads(data)
            reason = reply.get('reason')
            result['openReason'] = reason if reason in ('operation_failed','registration_changed','storage_maintenance_required') else ('none' if not reason else 'other')
            state = reply['state']
        except (ValueError, KeyError):
            state = 'unclassified'
        result['openState'] = state if state in ('opened','needs_attention') else 'unclassified'
        result['listenerClosed'] = application.running_origin(paths) is None
        result['conversationPreserved'] = prior == sessions()
        result['registrations'] = registered(db)
        result['passed'] = bool(result['openExit']==0 and result['openState']=='opened' and result['stopped']
            and result['pairingIssued'] and result['registrations']==1 and result['listenerClosed']
            and result['conversationPreserved'] and all(result[i] is not None for i in ('readySeconds','browserLaunchSeconds','registrationSeconds')))
    finally:
        if proc.poll() is None:
            proc.terminate(); proc.wait(timeout=45)
        if launch.is_file():
            pid=json.loads(launch.read_bytes())['pid']
            marker=Path('/proc')/str(pid)
            if marker.exists() and marker.stat().st_uid == os.getuid() and os.getpgid(pid)==pid:
                os.killpg(pid,signal.SIGTERM)
        output.write_text(json.dumps(result,sort_keys=True)+'\n')
    assert result['passed']


if __name__ == '__main__':
    os.umask(0o077)
    main()
