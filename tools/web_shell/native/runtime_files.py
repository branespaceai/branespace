"""Private portable-runtime trees shared by platform preparation commands."""

import os
import stat
from pathlib import Path

from tools.release_foundation.errors import ReleaseValidationError


def private_tree(root: Path) -> None:
    for path in (root, *sorted(root.rglob("*"))):
        info = path.lstat()
        if stat.S_ISLNK(info.st_mode):
            target = Path(os.readlink(path))
            if target.is_absolute() or not path.resolve(strict=True).is_relative_to(root):
                raise ReleaseValidationError("runtime link escapes the prepared tree")
        elif stat.S_ISDIR(info.st_mode):
            path.chmod(0o700)
        elif stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
            path.chmod(0o700 if info.st_mode & 0o111 else 0o600)
        else:
            raise ReleaseValidationError("runtime contains an unsupported filesystem entry")
