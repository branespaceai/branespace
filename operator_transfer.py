"""A fixed, authenticated media and receipt exchange. No session channel receives a shell."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import sys
import tempfile


MEDIA = {
    "prepared": ("BRANEPREP", 896 * 1024**2),
    "release": ("BRANEREL", 384 * 1024**2),
    "catalog": ("BRANESIGN", 64 * 1024**2),
}
EVIDENCE = {"inputs":"desktop-inputs.json","direct-manifest":"direct-payload.json","chocolatey-manifest":"chocolatey-payload.json","browser":"edge-observation.json","native":"guest-native.jsonl"}

def recipe_exchange():
    spec=importlib.util.spec_from_file_location("recipe_exchange",Path(__file__).with_name("recipe_exchange.py"))
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module);return module


def main():
    gc = os.environ.get("SSH_ORIGINAL_COMMAND", "")
    root = Path(sys.argv[1]).resolve(strict=True)
    if root.name!="branespace-windows11-ephemeral" or not (root/"console/authorized").is_file() or os.getuid()==0:
        raise ValueError("Unexpected transfer root")
    if gc=="close-run":
        (root/"operator-finished").touch(exist_ok=True)
        print("Closing this isolated attempt.");return
    if gc=="get-progress":
        path=root/"native-client-receipt.jsonl"
        if not path.is_file() or path.is_symlink() or path.stat().st_size>80000:raise ValueError("No bounded native progress")
        with path.open("rb") as source:sys.stdout.buffer.write(source.read(80000))
        return
    if gc in ("select-recipe","get-recipe-source","put-unsigned-recipe"):
        exchange=recipe_exchange();area=root/"evidence"
        core=json.loads((Path(__file__).parent/"guest/prepared-tuple.json").read_bytes())["core"]
        if gc=="select-recipe":
            body=sys.stdin.buffer.read(8193)
            if not 1<=len(body)<=8192:raise ValueError("Invalid selection size")
            value=exchange.pins(body,area/"chocolatey-payload.json",core)
            with (area/"recipe-selection.json").open("xb") as f:f.write(exchange.bridge.encoded(value))
            print("Independent recipe pins received.");return
        if gc=="get-recipe-source":
            raw,_,_=exchange.approved(area,core);sys.stdout.buffer.write(raw);return
        header=sys.stdin.buffer.readline(100)
        if not re.fullmatch(rb"[0-9a-f]{64} [0-9]{3,8}\n",header):raise ValueError("Invalid recipe size or digest")
        expected,count=header.split();count=int(count)
        if not 512<=count<=17*1024**2:raise ValueError("Unexpected recipe package size")
        body=sys.stdin.buffer.read(count+1)
        if len(body)!=count or hashlib.sha256(body).hexdigest()!=expected.decode():raise ValueError("Recipe digest differs")
        print(json.dumps(exchange.admit_return(area,body,core,root/"unsigned-chocolatey"),sort_keys=True));return
    if gc.startswith("get-") and gc[4:] in EVIDENCE:
        name=EVIDENCE[gc[4:]]
        file=root/"evidence"/name
        if not file.is_file() or file.is_symlink() or file.stat().st_size>(32768 if name=="guest-native.jsonl" else 8192):
            raise ValueError("Closed receipt is not ready")
        sys.stdout.buffer.write(file.read_bytes());return
    if not gc.startswith("stage-") or gc[6:] not in MEDIA:
        raise ValueError("Unsupported noninteractive operation")
    who=gc[6:]
    label,limit=MEDIA[who]
    header=sys.stdin.buffer.readline(192)
    if not re.fullmatch(rb"[0-9a-f]{64} [0-9]{3,10}\n",header):
        raise ValueError("Invalid media coordinate")
    expected,count=header.split()
    count=int(count)
    if not 32*1024<=count<=limit:
        raise ValueError("Unexpected media size")
    inbox=root/"media"
    output=inbox/(who+".iso")
    if output.exists() or (inbox/(who+".mounted")).exists():
        raise ValueError("This stage already has media")
    os.umask(0o077)
    digest=hashlib.sha256()
    with tempfile.NamedTemporaryFile(dir=inbox) as tmp:
        remaining=count
        while remaining:
            block=sys.stdin.buffer.read(min(remaining,1024**2))
            if not block: raise EOFError("Incomplete media")
            tmp.write(block);digest.update(block);remaining-=len(block)
        if sys.stdin.buffer.read(1) or digest.hexdigest()!=expected.decode():
            raise ValueError("Media size or digest differs")
        tmp.flush()
        tmp.seek(16*2048)
        primary=tmp.read(80)
        if primary[:7]!=b"\x01CD001\x01" or primary[40:72].rstrip(b" \x00")!=label.encode("ascii"):
            raise ValueError("Unexpected read-only media identity")
        os.fsync(tmp.fileno())
        os.link(tmp.name,output)
        output.chmod(0o400)
    print(json.dumps({"media":who,"bytes":count,"sha256":digest.hexdigest()}),flush=True)


if __name__=="__main__":
    try:
        main()
    except (OSError,ValueError,EOFError):
        sys.stderr.write("Private transfer unavailable or outside its fixed scope.\n")
        sys.exit(1)
