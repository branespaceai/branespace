"""Run the public Ubuntu baseline in two boots of one fresh disposable KVM guest."""

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time

QA = Path(__file__).resolve().parent
sys.path.insert(0, str(QA))
from receipt import admit, admit_failure

SELECTION = json.loads((QA / 'selection.json').read_bytes())
SIMPLE = {'identity', 'package-verified', 'ordinary-session', 'observer-readable', 'blank',
          'catalog-checked', 'prepared', 'personal-ready', 'sample-ready', 'open-requested',
          'stop-requested', 'completed'}


def check(condition, message):
    if not condition:
        raise ValueError(message)


def closed_records(path):
    if not path.exists():
        return [], None, None
    check(path.stat().st_size <= 1024 * 1024, 'oversize guest observation')
    stages, result, failure = [], None, None
    for raw in path.read_bytes().splitlines():
        if not raw.startswith(b'PUBLIC_QA '):
            continue
        line = raw[len(b'PUBLIC_QA '):].decode('ascii')
        if line.startswith('result '):
            check(result is None, 'duplicate guest result')
            result = admit(json.loads(line[len('result '):]))
        elif line.startswith('failure '):
            check(failure is None, 'duplicate guest failure')
            failure = admit_failure(json.loads(line.removeprefix('failure ')))
        elif line in SIMPLE or re.fullmatch(r'(exit [0-9]{1,3}|failed (identity|vendor|package|principal|first-open) [0-9]{1,3})', line):
            stages.append(line)
        else:
            raise ValueError('unexpected guest observation')
    check(len(stages) <= len(SIMPLE) + 2, 'excess guest progress')
    return stages, result, failure


def seed(stage, phase):
    folder = stage / phase
    folder.mkdir()
    for name in ('guest.sh', 'open.py', 'browser.py', 'receipt.py'):
        shutil.copyfile(QA / name, folder / name)
    # Rock Ridge preserves the runner's restrictive umask and ownership. Only
    # the two public helpers used by the guest's ordinary account need reading.
    folder.chmod(0o755)
    for name in ('open.py', 'browser.py'):
        (folder / name).chmod(0o444)
    command = (
        'set -eu; mkdir -p /mnt/braneq; '
        'mount -o ro,nosuid,nodev,noexec "$(blkid -L cidata || blkid -L CIDATA)" /mnt/braneq; '
        'systemctl mask --runtime --now serial-getty@hvc0.service >/dev/null 2>&1 || true; '
        f'rc=0; bash /mnt/braneq/guest.sh {phase} >/run/branespace-public-qa.log 2>&1 || rc=$?; '
        'printf "\\nPUBLIC_QA exit %d\\n" "$rc" >/dev/hvc0; sync; systemctl --no-block poweroff'
    )
    cloud = {'users': [], 'ssh_pwauth': False, 'disable_root': True, 'ssh_genkeytypes': [],
             'runcmd': [['/bin/bash', '-c', command]]}
    (folder / 'user-data').write_text('#cloud-config\n' + json.dumps(cloud) + '\n')
    (folder / 'meta-data').write_text(f'instance-id: public-ubuntu-desktop-r3-{phase}\nlocal-hostname: braneqa\n')
    network = {'uplink': {'match': {'name': 'en*'}, 'dhcp4': True}} if phase == 'provision' else {}
    (folder / 'network-config').write_text(json.dumps({'version': 2, 'ethernets': network}) + '\n')
    iso = stage / f'{phase}.iso'
    subprocess.run(['genisoimage', '-quiet', '-R', '-J', '-volid', 'cidata', '-o', iso, folder], check=True)
    return iso


def boot(stage, phase, host_vendor):
    iso = seed(stage, phase)
    proof = stage / f'{phase}.proof'
    proof.touch(mode=0o600)
    command = ['sudo', '-n', 'timeout', '--kill-after=12s', '660s' if phase == 'provision' else '420s',
               'qemu-system-x86_64', '-accel', 'kvm', '-machine', 'q35', '-cpu', 'host', '-smp', '3',
               '-m', '5120', '-nographic', '-no-reboot', '-monitor', 'none', '-serial', 'stdio',
               '-nic', 'user,model=virtio-net-pci' if phase == 'provision' else 'none',
               '-device', 'virtio-serial-pci', '-chardev', f'file,id=proof,path={proof}', '-device', 'virtconsole,chardev=proof',
               '-drive', 'if=pflash,format=raw,readonly=on,file=/usr/share/OVMF/OVMF_CODE_4M.fd',
               '-drive', f'if=pflash,format=raw,file={stage/"vars.fd"}',
               '-drive', f'if=virtio,format=qcow2,file={stage/"guest.qcow2"}',
               '-drive', f'if=virtio,format=raw,readonly=on,file={iso}']
    start = time.monotonic()
    with (stage / f'{phase}.log').open('xb') as private:
        run = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=private, stderr=private)
    stages, result, failure = closed_records(proof)
    if result is not None:
        check(result['cpuVendor'] == host_vendor, 'guest CPU vendor differs from host')
    report = dict(phase=phase, bootSeconds=round(time.monotonic()-start, 3), qemuExit=run.returncode,
                  stages=stages, native=result, observerFailure=failure)
    print('PUBLIC_UBUNTU_DESKTOP ' + json.dumps(report, sort_keys=True), flush=True)
    wanted = ['identity','package-verified','exit 0'] if phase == 'provision' else [
        'identity','ordinary-session','observer-readable','blank','catalog-checked','prepared',
        'personal-ready','sample-ready','open-requested','stop-requested','completed','exit 0']
    check(run.returncode == 0 and failure is None and stages == wanted, 'guest phase incomplete')
    if phase == 'observe':
        check(result is not None and result['passed'] is True, 'ordinary Open/Stop incomplete')
    else:
        check(result is None, 'product observation in connected provision phase')


def main():
    os.umask(0o077)
    check(os.uname().machine == 'x86_64', 'native AMD64 host required')
    vendor = set(re.findall(r'^vendor_id\s*:\s*(\w+)$', Path('/proc/cpuinfo').read_text(), re.M))
    check(len(vendor) == 1, 'inconsistent CPU vendor')
    host_vendor = vendor.pop()
    check(re.fullmatch(r'[A-Za-z0-9_]{1,24}', host_vendor), 'unrecognized CPU vendor format')
    print('PUBLIC_UBUNTU_DESKTOP ' + json.dumps({'hostVendor': host_vendor}), flush=True)
    subprocess.run(['sudo','-n','python3','-I','-c',
        'import fcntl,os; fd=os.open("/dev/kvm",os.O_RDWR); assert fcntl.ioctl(fd,0xae00,0)==12; os.close(fcntl.ioctl(fd,0xae01,0)); os.close(fd)'], check=True)
    print('PUBLIC_UBUNTU_DESKTOP ' + json.dumps({'kvmApi':12, 'vmCreated':True, 'applicationGuestNetworkDevices':0,
          'packageSha256':SELECTION['packageSha256'], 'package':SELECTION['package']}),flush=True)
    with tempfile.TemporaryDirectory(prefix='public-ubuntu-desktop-') as name:
        stage = Path(name)
        image = stage / 'canonical.qcow2'
        subprocess.run(['curl','--disable','-fsSL','--proto','=https','--proto-redir','=https',
                        '--max-time','200',SELECTION['imageUrl'],'-o',image], check=True)
        with image.open('rb') as stream:
            check(hashlib.file_digest(stream,'sha256').hexdigest() == SELECTION['imageSha256'], 'Canonical image digest differs')
        check(json.loads(subprocess.check_output(['qemu-img','info','--output=json',image]))['format']=='qcow2', 'image format differs')
        shutil.copyfile('/usr/share/OVMF/OVMF_VARS_4M.fd',stage / 'vars.fd')
        subprocess.run(['qemu-img','create','-q','-f','qcow2','-F','qcow2','-b',image,stage / 'guest.qcow2','15G'],check=True)
        boot(stage,'provision',host_vendor)
        boot(stage,'observe',host_vendor)


if __name__ == '__main__':
    main()
