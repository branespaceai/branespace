"""Prepare a per-attempt SSH identity and one permitted loopback browser destination."""
import json
import os
from pathlib import Path
import re
import subprocess


root=Path(__file__).resolve().parent
work=Path(os.environ["RUNNER_TEMP"])/"branespace-windows11-ephemeral"
work.mkdir(mode=0o700,exist_ok=False)
area=work/"console"
area.mkdir(mode=0o700)
(work/"media").mkdir(mode=0o700)
(work/"evidence").mkdir(mode=0o700)
port=json.loads((root/"relay-coordinate.json").read_bytes())
account=os.environ["USER"]
if account!="runner" or os.getuid()==0 or os.environ.get("RUNNER_ENVIRONMENT")!="github-hosted": raise RuntimeError("Expected hosted runner account")
os.umask(0o077)
key=area/"ephemeral-host"
subprocess.run(["/usr/bin/ssh-keygen","-q","-t","ed25519","-N","","-C","branespace-single-use-windows-console","-f",str(key)],check=True)
known=(root/"operator-key.pub").read_text().strip()
if not re.fullmatch(r"ssh-ed25519 [A-Za-z0-9+/=]+ branespace-windows-evaluation-one-run",known):
    raise RuntimeError("Unexpected operator key")
allowed=area/"authorized"
allowed.write_text('restrict,port-forwarding,permitopen="127.0.0.1:'+str(port["novnc_port"])+'" '+known+"\n")
cfg=area/"sshd.conf"
cfg.write_text("\n".join([
    "ListenAddress 127.0.0.1","Port "+str(port["ssh_port"]),"HostKey "+str(key),
    "PidFile "+str(area/"sshd.pid"),"AuthorizedKeysFile "+str(allowed),
    "PermitRootLogin no","PasswordAuthentication no","KbdInteractiveAuthentication no","PubkeyAuthentication yes",
    "UsePAM yes","AuthenticationMethods publickey","PermitTTY no","AllowAgentForwarding no","X11Forwarding no","AllowUsers "+account,
    "AllowTcpForwarding local","PermitOpen 127.0.0.1:"+str(port["novnc_port"]),"PermitListen none",
    "ForceCommand /usr/bin/python3 -I -B "+str(root/"operator_transfer.py")+" "+str(work),
    "PermitUserEnvironment no","LogLevel ERROR","LoginGraceTime 15","MaxAuthTries 2",
])+"\n")
# GitHub's Ubuntu image ships OpenSSH. The system directory is for privilege separation.
subprocess.run(["sudo","-n","install","-d","-m","0755","/run/sshd"],check=True)
subprocess.run(["sudo","-n","/usr/sbin/sshd","-t","-f",str(cfg)],check=True)
