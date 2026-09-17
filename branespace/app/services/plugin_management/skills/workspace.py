from __future__ import annotations

import os
from contextlib import ExitStack
from pathlib import Path, PurePosixPath
from uuid import uuid4

from branespace.app.runtime.plugin_runtime_artifact_filesystem import (
    PluginRuntimeArtifactError,
    _open_directory_chain,
)


def materialize_skill(inputs: Path, contents: dict[str, bytes]) -> str:
    """Copy admitted bytes into a new private workspace directory; never execute them."""
    directory_name = f"skill-{uuid4().hex}"
    with ExitStack() as stack:
        root = os.open("/", os.O_RDONLY | os.O_DIRECTORY)
        stack.callback(os.close, root)
        directory = stack.enter_context(
            _open_directory_chain(
                root_descriptor=root,
                components=inputs.absolute().parts[1:],
                error_type=PluginRuntimeArtifactError,
                message="Skill workspace is unavailable.",
                verify_after=False,
            )
        )
        os.mkdir(directory_name, mode=0o700, dir_fd=directory)
        package = os.open(
            directory_name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory
        )
        stack.callback(os.close, package)
        directories = {(): package}
        for path, content in sorted(contents.items()):
            parts = PurePosixPath(path).parts
            for length in range(1, len(parts)):
                key = parts[:length]
                if key not in directories:
                    parent = directories[key[:-1]]
                    os.mkdir(key[-1], mode=0o700, dir_fd=parent)
                    child = os.open(
                        key[-1], os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent
                    )
                    stack.callback(os.close, child)
                    directories[key] = child
            descriptor = os.open(
                parts[-1],
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                0o600,
                dir_fd=directories[parts[:-1]],
            )
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(content)
        with _open_directory_chain(
            root_descriptor=root,
            components=inputs.absolute().parts[1:],
            error_type=PluginRuntimeArtifactError,
            message="Skill workspace changed.",
            verify_after=False,
        ) as current:
            before, after = os.fstat(directory), os.fstat(current)
            if (before.st_dev, before.st_ino) != (after.st_dev, after.st_ino):
                raise PluginRuntimeArtifactError("Skill workspace changed.")
    return str(inputs / directory_name)
