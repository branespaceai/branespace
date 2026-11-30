"""The EL10 DNF4 manager hook. Only the installed OS interpreter imports it."""

import ctypes
import hashlib
import json
import os
import platform
import sqlite3
import stat
import uuid
from contextlib import closing, contextmanager
from pathlib import Path

import dnf
import dnf.exceptions
import dnf.lock
import dnf.rpm.transaction
import dnf.transaction as action
import hawkey
import libdnf.transaction as history
import rpm

APP = "branespace"
HELPER = "branespace-dnf4-transaction"
APPLICATION = Path("/opt/branespace")
PENDING = Path("/opt/.branespace.branespace-update-pending")
SOURCE = Path("/usr/lib/python3.12/site-packages/dnf-plugins/branespace_transaction.py")
LIBRARY = Path("/usr/libexec/branespace-dnf4-transaction.so")
HELPER_FILES = {str(SOURCE), str(LIBRARY)} | {
    str(SOURCE.parent / "__pycache__" / ("branespace_transaction.cpython-312" + mode + ".pyc"))
    for mode in ("", ".opt-1", ".opt-2")
}
HISTORY = Path("/var/lib/dnf/history.sqlite")
KEY = "file:///etc/pki/rpm-gpg/branespace-application.asc"
INCOMING = (action.PKG_INSTALL, action.PKG_UPGRADE, action.PKG_REINSTALL)
OUTGOING = (action.PKG_UPGRADED, action.PKG_REINSTALLED, action.PKG_REMOVE)


def require(ok, message):
    if not ok:
        raise dnf.exceptions.Error("Branespace: " + message)


def exists(path):
    try:
        path.lstat()
        return True
    except FileNotFoundError:
        return False


def ancestry(path):
    require(
        path.is_absolute() and path.resolve(strict=True) == path, "indirect installation-owner path"
    )
    for entry in (path, *path.parents):
        info = entry.lstat()
        require(
            stat.S_ISDIR(info.st_mode) and info.st_uid == 0 and not info.st_mode & 0o022,
            "unprotected installation-owner directory",
        )


def protected(path, *, executable_file=False):
    ancestry(path.parent)
    info = path.lstat()
    require(
        stat.S_ISREG(info.st_mode)
        and info.st_uid == 0
        and info.st_nlink == 1
        and not info.st_mode & 0o022,
        "unprotected package-manager file",
    )
    if executable_file:
        require(
            info.st_gid == 0 and stat.S_IMODE(info.st_mode) == 0o644, "unexpected helper file mode"
        )
    return info


@contextmanager
def checked_stream(path, maximum, *, executable_file=False):
    before = protected(path, executable_file=executable_file)
    require(0 < before.st_size <= maximum, "package-manager file size is outside its bound")
    with open(
        path, "rb", opener=lambda name, flags: os.open(name, flags | os.O_NOFOLLOW | os.O_NONBLOCK)
    ) as f:
        opened = os.fstat(f.fileno())
        require(os.path.samestat(before, opened), "package-manager file was replaced")
        yield f
        after = os.fstat(f.fileno())
        require(
            os.path.samestat(after, path.lstat())
            and opened.st_size == after.st_size
            and opened.st_ctime_ns == after.st_ctime_ns,
            "package-manager file changed during review",
        )


def checked_file(path, maximum, *, contents=False, executable_file=False):
    with checked_stream(path, maximum, executable_file=executable_file) as stream:
        data = stream.read(maximum + 1)
        require(len(data) <= maximum, "package-manager file exceeded its size bound")
        return data if contents else hashlib.sha256(data).hexdigest()


def identity(p):
    return p.name, int(p.e or 0), p.v, p.r, p.arch


def installed(name):
    ts = rpm.TransactionSet()
    matches = iter(ts.dbMatch("name", name))
    item = next(matches, None)
    require(next(matches, None) is None, "multiple installed package identities")
    return item


def header_identity(header):
    return (
        header["name"],
        int(header["epoch"] or 0),
        header["version"],
        header["release"],
        header["arch"],
    )


def helper_files(header, *, installed_files):
    require(
        header and header["name"] == HELPER and header["filedigestalgo"] == 8,
        "invalid helper RPM header",
    )
    rows = header.sprintf(
        "[%{FILENAMES} %{FILEMODES:octal} %{FILEUSERNAME} %{FILEGROUPNAME} %{FILEDIGESTS}\\n]"
    ).splitlines()
    files = {}
    for row in rows:
        name, mode, user, group, digest = row.split()
        require(
            name in HELPER_FILES
            and name not in files
            and int(mode, 8) == stat.S_IFREG | 0o644
            and user == group == "root"
            and len(digest) == 64,
            "unexpected helper RPM file",
        )
        if installed_files:
            require(
                checked_file(Path(name), 16 * 1024 * 1024, executable_file=True) == digest,
                "installed helper differs from its RPM",
            )
        files[name] = digest
    require(files.keys() == HELPER_FILES, "missing helper RPM files")
    return files


def selected(p, channel):
    require(
        channel == "production" and p.reponame == "branespace-production",
        "the package was not selected from the configured Branespace channel",
    )
    repo = p.repo
    require(
        repo.gpgcheck
        and repo.repo_gpgcheck
        and not repo.skip_if_unavailable
        and repo.sslverify
        and tuple(repo.gpgkey) == (KEY,),
        "signed repository or package verification is unavailable",
    )
    protected(Path("/etc/pki/rpm-gpg/branespace-application.asc"))
    kind, digest = p.chksum
    require(
        kind == hawkey.CHKSUM_SHA256 and len(digest) == 32 and p.arch == os.uname().machine,
        "unsupported checksum or host architecture",
    )
    return os.fsencode(p.localPkg()), bytes(digest).hex()


def host_distribution():
    release = platform.freedesktop_os_release()
    scope = f"{release.get('ID')}/{release.get('VERSION_ID')}"
    machine = os.uname().machine
    require(
        scope == "centos/10"
        and machine in {"aarch64", "x86_64"}
        or scope == "rhel/10.3"
        and machine == "x86_64",
        "unsupported native DNF4 distribution or architecture",
    )
    return scope


def current_channel(p, scope):
    selection = APPLICATION / "distribution.json"
    if exists(APPLICATION):
        ancestry(APPLICATION)
        if exists(selection):
            record = json.loads(checked_file(selection, 64 * 1024, contents=True))
            require(
                record["schema"] == "branespace.application_distribution.v1"
                and record["platform"] == "linux"
                and record["linux_distribution"] == scope
                and record["architecture"]
                == ("arm64" if os.uname().machine == "aarch64" else "x86_64")
                and record["installation_owner"] == "dnf"
                and record["channel"] == "production",
                "invalid installed channel selection",
            )
            return record["channel"]
        require(
            exists(PENDING) and stat.S_IMODE(protected(PENDING).st_mode) == 0o600,
            "the installed channel selection is missing without a protected pending transaction",
        )
    # A recovery must independently match the original captured whole RPM.
    require(p.reponame == "branespace-production", "unknown repository")
    return "production"


def helper_candidate(package, channel):
    raw_path, digest = selected(package, channel)
    path = Path(os.fsdecode(raw_path))
    with checked_stream(path, 32 * 1024 * 1024) as stream:
        data = stream.read(32 * 1024 * 1024 + 1)
        require(
            len(data) <= 32 * 1024 * 1024 and hashlib.sha256(data).hexdigest() == digest,
            "helper differs from the signed repository digest",
        )
        stream.seek(0)
        header = rpm.TransactionSet().hdrFromFdno(stream.fileno())
    require(header_identity(header) == identity(package), "selected helper RPM identity changed")
    return helper_files(header, installed_files=False)


class Native:
    def __init__(self):
        self.api = ctypes.CDLL(str(LIBRARY))
        pointer = ctypes.c_void_p
        chars = ctypes.c_char_p
        for name, arguments, result in (
            ("begin_for_distribution", [chars] * 7 + [ctypes.c_uint, chars], pointer),
            ("complete", [pointer, pointer, chars], ctypes.c_int),
            ("close", [pointer], None),
            ("lock", [], pointer),
            ("unlock", [pointer], None),
            ("cleanup", [], pointer),
            ("cleanup_close", [pointer], None),
        ):
            function = getattr(self.api, "brane_dnf4_" + name)
            function.argtypes, function.restype = arguments, result
            setattr(self, name, function)


def history_db():
    for suffix in ("", "-wal", "-shm", "-journal"):
        path = Path(str(HISTORY) + suffix)
        if not suffix or exists(path):
            protected(path)
    return sqlite3.connect(HISTORY.as_uri() + "?mode=ro", uri=True, timeout=1)


class BranespaceTransaction(dnf.Plugin):
    name = "branespace_transaction"

    def __init__(self, base, cli):
        super().__init__(base, cli)
        self.base = base
        self.native = self.handle = self.cleanup = None

    def config(self):
        try:
            retained = exists(APPLICATION) or exists(PENDING)
        except OSError:
            retained = True
        if retained:
            self.base.conf.protected_packages = (*self.base.conf.protected_packages, HELPER)

    def pre_transaction(self):
        try:
            self._prepare()
        except dnf.exceptions.Error:
            self._close()
            raise
        except Exception as exc:
            self._close()
            raise dnf.exceptions.Error(
                "Branespace could not establish native transaction custody"
            ) from exc

    def _prepare(self):
        items = list(self.base.transaction)
        target = [i for i in items if i.pkg.name in (APP, HELPER)]
        if not target:
            return
        conf = self.base.conf
        require(
            os.getuid() == os.geteuid() == 0
            and os.getgid() == os.getegid()
            and conf.installroot == "/"
            and conf.persistdir == str(HISTORY.parent)
            and conf.history_record
            and set(conf.tsflags) <= {"nodocs"},
            "unsupported DNF transaction",
        )
        require(
            not self.handle
            and not self.cleanup
            and all(i.action in (*INCOMING, *OUTGOING) for i in target),
            "unsupported package operation",
        )
        lock = Path(dnf.lock.build_rpmdb_lock(conf.persistdir, True).target)
        require(
            checked_file(lock, 32, contents=True).strip() == str(os.getpid()).encode(),
            "DNF does not own its pre-transaction lock",
        )
        old_helper = installed(HELPER)
        require(old_helper is not None, "the installed transaction helper is unavailable")
        self.helper = helper_files(old_helper, installed_files=True)
        self.native = Native()
        app = [i for i in target if i.pkg.name == APP]
        removing_helper = any(
            i.pkg.name == HELPER and i.action == action.PKG_REMOVE for i in target
        )
        if removing_helper:
            require(
                not app and installed(APP) is None,
                "remove Branespace and settle its owners before removing its helper",
            )
            self.cleanup = self.native.cleanup()
            require(
                self.cleanup, "pending application work prevents removing its transaction helper"
            )
            return
        require(app, "upgrade or reinstall the helper with the matching Branespace package")
        incoming = [i.pkg for i in app if i.action in INCOMING]
        outgoing = [i.pkg for i in app if i.action in OUTGOING]
        require(len(incoming) <= 1 and len(outgoing) <= 1, "ambiguous Branespace transaction")
        p = (incoming or outgoing)[0]
        scope = host_distribution()
        self.version = identity(p)[1:]
        helper_in = [i.pkg for i in target if i.pkg.name == HELPER and i.action in INCOMING]
        require(len(helper_in) <= 1 and (not helper_in or incoming), "ambiguous helper transaction")
        package, digest = None, None
        if incoming:
            channel = current_channel(p, scope)
            package, digest = selected(p, channel)
            if helper_in:
                require(
                    identity(helper_in[0])[1:] == self.version,
                    "application and helper coordinates differ",
                )
                self.helper = helper_candidate(helper_in[0], channel)
            else:
                require(
                    header_identity(old_helper)[1:] == self.version,
                    "installed helper does not match the application",
                )
        else:
            require(
                len(app) == 1 and app[0].action == action.PKG_REMOVE,
                "unsupported application removal",
            )
            require(
                header_identity(old_helper)[1:] == self.version,
                "installed helper differs from removal selection",
            )
            if exists(APPLICATION):
                current_channel(p, scope)
        self.selection = sorted((*identity(i.pkg), i.action) for i in items)
        require(0 < len(self.selection) <= 100000, "unbounded DNF selection")
        with closing(history_db()) as db:
            (self.prior,) = db.execute("SELECT COALESCE(MAX(id),0) FROM trans").fetchone()
        self.operation = str(uuid.uuid4())
        self.comment = (conf.comment or "") + " branespace:" + self.operation
        require(len(self.comment) <= 4096, "unbounded transaction comment")
        conf.comment = self.comment
        self.removing = not incoming
        if incoming and not exists(APPLICATION) and not exists(PENDING):
            require(
                installed(APP) is None, "installed application is missing from its protected path"
            )
            self.cleanup = self.native.cleanup()
            require(self.cleanup, "retained state blocks a fresh installation")
            self.native.cleanup_close(self.cleanup)
            self.cleanup = None
            return
        error = ctypes.create_string_buffer(512)
        self.handle = self.native.begin_for_distribution(
            self.operation.encode(),
            package,
            digest.encode() if digest else None,
            p.v.encode(),
            p.r.encode(),
            p.arch.encode(),
            scope.encode(),
            int(p.e or 0),
            error,
        )
        require(
            self.handle, error.value.decode(errors="replace") or "native owner preparation failed"
        )

    def transaction(self):
        if not self.handle:
            return
        try:
            with dnf.lock.build_rpmdb_lock(self.base.conf.persistdir, True):
                lease = self.native.lock()
                require(lease, "a competing or unavailable RPM writer prevents completion")
                try:
                    self._complete(lease)
                finally:
                    self.native.unlock(lease)
        except Exception as exc:
            detail = (
                str(exc)
                if isinstance(exc, dnf.exceptions.Error)
                else "native evidence is unavailable"
            )
            raise dnf.exceptions.Error(
                "Branespace could not confirm the package transaction. "
                + detail
                + ". Outstanding work remains held for explicit native repair."
            ) from exc
        finally:
            self._close()

    def _complete(self, lease):
        own = self.base.history.get_current()
        require(
            own and own.return_code == 0 and own.comment == self.comment and own.tid > self.prior,
            "DNF has not confirmed this operation succeeded",
        )
        with closing(history_db()) as db:
            records = db.execute(
                "SELECT id,dt_end,state,comment,rpmdb_version_end FROM trans WHERE id>? LIMIT 2",
                (self.prior,),
            ).fetchall()
            require(len(records) == 1, "another native transaction intervened")
            tid, ended, state, comment, generation = records[0]
            require(
                tid == own.tid
                and ended
                and state == history.TransactionState_DONE
                and comment == self.comment,
                "the durable DNF result differs",
            )
            actual = db.execute(
                "SELECT r.name,r.epoch,r.version,r.release,r.arch,i.action,i.state FROM trans_item i "
                "LEFT JOIN rpm r ON r.item_id=i.item_id WHERE i.trans_id=? LIMIT 100001",
                (tid,),
            ).fetchall()
        require(
            len(actual) == len(self.selection)
            and all(row[-1] == history.TransactionItemState_DONE for row in actual)
            and sorted(row[:-1] for row in actual) == self.selection,
            "DNF item actions or completion changed",
        )
        native_db = dnf.rpm.transaction.TransactionWrapper()
        try:
            require(
                generation and generation == native_db.dbCookie() == own.end_rpmdb_version,
                "the RPM database changed after DNF committed",
            )
        finally:
            native_db.close()
        current = installed(HELPER)
        require(
            current
            and header_identity(current)[1:] == self.version
            and helper_files(current, installed_files=True) == self.helper,
            "the installed transaction helper changed",
        )
        error = ctypes.create_string_buffer(512)
        require(
            self.native.complete(self.handle, lease, error),
            error.value.decode(errors="replace") or "native file completion failed",
        )

    def _close(self):
        if self.handle:
            self.native.close(self.handle)
            self.handle = None
        if self.cleanup:
            self.native.cleanup_close(self.cleanup)
            self.cleanup = None

    def __del__(self):
        self._close()
