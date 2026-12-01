"""Check the selected PowerShell source and the native Authenticode block without running it."""

import argparse
import base64
import hashlib
import re
from pathlib import Path


def check(condition, reason):
    if not condition:
        raise ValueError(reason)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def unsigned(raw, expected):
    check(re.fullmatch('[a-f0-9]{64}', expected) and digest(raw)==expected and 0<len(raw)<=65536
          and raw.isascii() and b'\r' not in raw and b'\0' not in raw and raw.endswith(b'\n')
          and b'# SIG #' not in raw, 'The original production bootstrap changed or already carries a signature.')


def exact_body(original, signed, expected):
    unsigned(original, expected)
    check(len(original)<len(signed)<=65536 and signed.startswith(original),
          'The signed artifact changed the original bootstrap bytes or exceeded the download boundary.')
    block=signed[len(original):]
    match=re.fullmatch(rb'\r\n# SIG # Begin signature block\r\n((?:# [A-Za-z0-9+/=]{1,64}\r\n)+)# SIG # End signature block\r\n',block)
    check(match is not None, 'The script contains content outside its single Authenticode comment block.')
    lines=match[1].splitlines(); parts=[line[2:] for line in lines]
    check(all(len(part)==64 for part in parts[:-1]),'The native signing envelope has ambiguous base64 lines.')
    encoded=b''.join(parts);cms=base64.b64decode(encoded,validate=True)
    check(0<len(cms)<65536 and cms[0]==0x30 and base64.b64encode(cms)==encoded,'Invalid CMS envelope encoding.')
    return cms


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--original',type=Path,required=True)
    p.add_argument('--expected',required=True);p.add_argument('--signed',type=Path)
    a=p.parse_args();source=a.original.read_bytes();unsigned(source,a.expected)
    if a.signed:exact_body(source,a.signed.read_bytes(),a.expected)
    print('The selected release bootstrap bytes match.')
