set -euo pipefail
umask 077
cd "$1"
export GNUPGHOME="$PWD/disposable-gnupg"
mkdir -m 700 "$GNUPGHOME" signed signing-rpm-db
gpg2 --batch --pinentry-mode loopback --passphrase '' --quick-generate-key 'Disposable Branespace EL10 R&D' rsa2048 sign 1d
gpg2 --batch --with-colons --list-keys > fixture-key-identity
fpr=$(awk -F: '$1=="fpr"{print $10; exit}' fixture-key-identity)
gpg2 --batch --armor --export "$fpr" > signed/branespace-application.asc
rpm --dbpath "$PWD/signing-rpm-db" --initdb
rpm --dbpath "$PWD/signing-rpm-db" --import signed/branespace-application.asc
for rev in 1 2; do
  dest="signed/r$rev"
  mkdir -m 700 "$dest"
  cp "unsigned/r$rev/"*.rpm "$dest/"
  rpmsign --define "_gpg_name $fpr" --define '__gpg /usr/bin/gpg2' --addsign "$dest/"*.rpm
  rpmkeys --dbpath "$PWD/signing-rpm-db" --checksig -v "$dest/"*.rpm > "signatures-r$rev.log"
  createrepo_c --checksum sha256 "$dest" > "repodata-r$rev.log"
  gpg2 --batch --armor --local-user "$fpr" --detach-sign --output "$dest/repodata/repomd.xml.asc" "$dest/repodata/repomd.xml"
  gpg2 --batch --verify "$dest/repodata/repomd.xml.asc" "$dest/repodata/repomd.xml"
done
/usr/bin/python3.12 -I -B -c '
import hashlib,json,pathlib
p=pathlib.Path("signed")
paths=[f for f in p.rglob("*") if f.is_file()]
digest=lambda f:hashlib.sha256(f.read_bytes()).hexdigest()
hashed={f.relative_to(p).as_posix():digest(f) for f in sorted(paths)}
details={}
for v in (1,2):
    d=json.loads(pathlib.Path(f"unsigned/r{v}/preparation.json").read_bytes())
    details[f"r{v}"]={k:d[k] for k in ("application_sha256","package_sha256","dnf4_helper_package_sha256","dnf4_helper_member_sha256","dnf4_helper_dependency","dnf_distribution")}
(p/"manifest.json").write_text(json.dumps({"scope":"disposable R&D signing only, native launcher plus synthetic desktop-release input","signed_file_sha256":hashed,"unsigned_inputs":details},indent=2,sort_keys=True)+"\n")
'
