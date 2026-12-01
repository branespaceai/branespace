"""Private installed-product custody for fixed Web Shell acceptance phases."""

from __future__ import annotations

import os
import signal
import stat
import subprocess
import tempfile
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field, replace
from pathlib import Path, PurePosixPath

from branespace.app.services.onboarding.provider_catalog import (
    LOCAL_RELEVANCE_PLUGIN_ID,
    LOCAL_SCHEDULER_PLUGIN_ID,
)
from tools.compatibility.compatibility_bundle_inventory import BoundPrivateTree
from tools.compatibility.compatibility_lock import MAX_RELEASE_FILES, CompatibilityLockError
from tools.plugin_source_release.capture import capture_repositories
from tools.plugin_source_release.model import (
    ROLE_CONTRACTS,
    CapturedFile,
    PluginSourceReleaseError,
    PluginSourceRepository,
)
from tools.release_foundation.errors import ReleaseValidationError
from tools.release_foundation.source_coordinates import (
    CORE_STEWARD_LAYOUT,
    SourcePin,
)
from tools.release_lock_creation import git_capture
from tools.web_shell.acceptance.phase_contracts import AcceptanceContext
from tools.web_shell.acceptance.web_shell_acceptance_contract import WebShellAcceptanceError
from tools.web_shell.runtime_harness import runtime_launcher as _launcher
from tools.web_shell.runtime_harness.runtime_launcher import TrustedLaunch
from tools.web_shell.runtime_harness.runtime_processes import (
    CoreLossOutcomeUnknown as _CoreLossOutcomeUnknown,
)
from tools.web_shell.runtime_harness.runtime_processes import (
    ParentLossOutcomeUnknown,
    SupervisedProcessSet,
    capture_supervised_processes,
    force_core_process_loss,
    force_parent_process_loss,
    force_shell_process_loss,
    raise_process_loss_failure,
    require_supervised_processes_closed,
    require_supervised_processes_current,
    settle_supervised_processes,
    wait_for_restarted_children,
)
from tools.web_shell.runtime_harness.runtime_setup import (
    PreparedOllamaAgenticProfile,
    initialize_installed_home,
    installed_workspace_directory,
    prepare_ollama_agentic_profile,
)
from tools.web_shell.runtime_harness.runtime_setup import (
    closed_environment as _closed_environment,
)

CORE_LOSS_SETTLE_SECONDS = 30.0
CoreLossOutcomeUnknown = _CoreLossOutcomeUnknown
_finish_process = _launcher.finish_process
_read_launch_line = _launcher.read_launch_line
_require_listener_closed = _launcher.require_listener_closed
_require_origin_closed = _launcher.require_origin_closed
_require_process_support = _launcher.require_process_support
_stop_process = _launcher.stop_process
_wait_for_process = _launcher.wait_for_process

_CONTEXT_ROLE_BY_RELEASE_ROLE = {
    "agentic_engine": "agentic_engine",
    "memory": "memory",
    "macos_computer_resource": "macos_computer",
    "ollama_provider": "ollama_provider",
    "openai_provider": "openai_provider",
    "public_text_link_filter": "public_text_link_filter",
    "spatial_local_lexical": "spatial_local_lexical",
}
_CORE_REPOSITORY_ROOT = Path(__file__).resolve().parents[3]


@dataclass(slots=True, repr=False)
class InstalledWebShell:
    process: subprocess.Popen[bytes] = field(repr=False)
    launch: TrustedLaunch = field(repr=False)
    _workspace: InstalledWebShellWorkspace = field(repr=False)
    _supervised: SupervisedProcessSet = field(repr=False)
    _closed: bool = False
    _parent_loss_outcome_unknown: bool = False

    def __repr__(self) -> str:
        return "InstalledWebShell(process=<private>, launch=<redacted>)"

    def require_running(self) -> None:
        if self._closed or _launcher.observe_process(self.process) is not None:
            raise WebShellAcceptanceError("installed Web Shell exited early")

    @contextmanager
    def expected_runtime_rollover(self) -> Iterator[None]:
        """Track an explicitly observed managed change on the retained launcher."""

        self.require_running()
        previous = self._supervised
        require_supervised_processes_current(previous)
        yield
        replacement = wait_for_restarted_children(
            self.process,
            previous,
            origin=self.launch.origin,
            deadline=time.monotonic() + CORE_LOSS_SETTLE_SECONDS,
        )
        self._workspace._record_settlement(previous)
        self._supervised = replacement

    def close(self) -> None:
        if self._closed:
            return
        failure: BaseException | None = None
        leader = None
        if not self._parent_loss_outcome_unknown:
            try:
                require_supervised_processes_current(self._supervised)
            except BaseException as exc:
                failure = exc
        try:
            if self._parent_loss_outcome_unknown:
                leader = _launcher.observe_process(self.process)
                if leader is None or leader.returncode != -signal.SIGKILL:
                    raise ParentLossOutcomeUnknown(
                        "installed Web Shell parent loss outcome is unknown"
                    )
                self._parent_loss_outcome_unknown = False
            else:
                leader = _stop_process(self.process)
        except BaseException as exc:
            failure = exc if failure is None else failure
        if leader is not None:
            try:
                settle_supervised_processes(self._supervised)
            except BaseException as exc:
                failure = exc if failure is None else failure
            try:
                _require_listener_closed(self.launch)
            except BaseException as exc:
                failure = exc if failure is None else failure
            try:
                _finish_process(self.process, leader=leader)
            except BaseException as exc:
                failure = exc if failure is None else failure
        if self.process.returncode is None:
            if failure is not None and not isinstance(failure, Exception):
                raise failure
            if self._parent_loss_outcome_unknown:
                raise ParentLossOutcomeUnknown(
                    "installed Web Shell parent loss outcome is unknown"
                ) from None
            raise WebShellAcceptanceError("installed Web Shell cleanup failed") from None
        self._closed = True
        try:
            self._workspace._record_settlement(self._supervised)
        except BaseException as exc:
            failure = exc if failure is None else failure
        finally:
            self._workspace._release(self)
        if failure is not None:
            if not isinstance(failure, Exception):
                raise failure
            if self._parent_loss_outcome_unknown:
                raise ParentLossOutcomeUnknown(
                    "installed Web Shell parent loss outcome is unknown"
                ) from None
            raise WebShellAcceptanceError("installed Web Shell cleanup failed") from None

    def force_core_loss(self) -> LifecycleObservation:
        return self._force_process_loss(force_core_process_loss, None, "Core")

    def force_shell_loss(self) -> LifecycleObservation:
        return self._force_process_loss(force_shell_process_loss, None, "Shell")

    def force_parent_loss(self) -> LifecycleObservation:
        return self._force_process_loss(force_parent_process_loss, -signal.SIGKILL, "parent")

    def _force_process_loss(
        self,
        effect: Callable[[subprocess.Popen[bytes], SupervisedProcessSet], None],
        expected_returncode: int | None,
        role: str,
    ) -> LifecycleObservation:

        if self._closed:
            raise WebShellAcceptanceError("installed Web Shell custody is closed")
        failure: BaseException | None = None
        leader = None
        try:
            effect(self.process, self._supervised)
            deadline = time.monotonic() + CORE_LOSS_SETTLE_SECONDS
            if expected_returncode is None:
                previous = self._supervised
                self._supervised = wait_for_restarted_children(
                    self.process, previous, origin=self.launch.origin, deadline=deadline
                )
                self._workspace._record_settlement(previous)
                # The product deliberately retains its launcher across a child crash.
                # Close the recovered generation before the consumer makes a fresh launch.
                leader = _stop_process(self.process)
                if leader.returncode not in {0, -signal.SIGTERM}:
                    raise WebShellAcceptanceError("recovered Web Shell did not close normally")
            else:
                leader = _wait_for_process(self.process, deadline=deadline)
                if leader is None:
                    raise WebShellAcceptanceError("installed Web Shell loss did not settle")
                if leader.returncode != expected_returncode:
                    raise WebShellAcceptanceError("installed Web Shell loss outcome was invalid")
        except BaseException as exc:
            failure = exc
        if isinstance(failure, ParentLossOutcomeUnknown):
            self._parent_loss_outcome_unknown = True
        if (
            leader is None
            and self.process.returncode is None
            and not self._parent_loss_outcome_unknown
        ):
            try:
                leader = _stop_process(self.process)
            except BaseException as exc:
                failure = exc if failure is None else failure
        if leader is not None or self.process.returncode is not None:
            actions = (
                lambda: settle_supervised_processes(self._supervised),
                lambda: _require_listener_closed(self.launch),
            )
            for action in actions:
                try:
                    action()
                except BaseException as exc:
                    failure = exc if failure is None else failure
        if leader is not None:
            try:
                _finish_process(self.process, leader=leader)
            except BaseException as exc:
                failure = exc if failure is None else failure
        if self.process.returncode is None:
            raise_process_loss_failure(failure, role=role)
        self._closed = True
        try:
            self._workspace._record_settlement(self._supervised)
        except BaseException as exc:
            if failure is None:
                failure = exc
        finally:
            self._workspace._release(self)
        if failure is not None:
            raise_process_loss_failure(failure, role=role)
        return LifecycleObservation(orphan_child_count=0, orphan_listener_count=0)

    def __enter__(self) -> InstalledWebShell:
        if self._closed:
            raise WebShellAcceptanceError("installed Web Shell custody is closed")
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> bool:
        del exc, traceback
        if exc_type is None:
            self.close()
        else:
            with suppress(BaseException):
                self.close()
        return False


@dataclass(frozen=True, slots=True)
class _RuntimeCatalogSnapshot:
    coordinates: tuple[tuple[str, Path, str, str, str], ...]
    plugin_ids: tuple[str, ...]
    tree_digests: tuple[str, ...]
    files: tuple[CapturedFile, ...] = field(repr=False)


@dataclass(frozen=True, slots=True)
class LifecycleObservation:
    orphan_child_count: int
    orphan_listener_count: int


@dataclass(slots=True, repr=False)
class InstalledWebShellWorkspace:
    """One exact catalog and reusable private home with serial launch custody."""

    _context: AcceptanceContext = field(repr=False)
    _temporary: tempfile.TemporaryDirectory[str] = field(repr=False)
    root: Path = field(repr=False)
    home: Path = field(repr=False)
    catalog_root: Path = field(repr=False)
    _catalog: _RuntimeCatalogSnapshot = field(repr=False)
    _root_identity: tuple[int, int] = field(repr=False)
    _home_identity: tuple[int, int] = field(repr=False)
    _catalog_identity: tuple[int, int] = field(repr=False)
    _active: InstalledWebShell | None = field(default=None, init=False, repr=False)
    _used_handoffs: set[str] = field(default_factory=set, init=False, repr=False)
    _prepared_profile: PreparedOllamaAgenticProfile | None = field(
        default=None, init=False, repr=False
    )
    _last_origin: str | None = field(default=None, init=False, repr=False)
    _settled_processes: list[SupervisedProcessSet] = field(
        default_factory=list, init=False, repr=False
    )
    _retained_launchers: list[subprocess.Popen[bytes]] = field(
        default_factory=list, init=False, repr=False
    )
    _unresolved_launchers: list[subprocess.Popen[bytes]] = field(
        default_factory=list, init=False, repr=False
    )
    _closed: bool = field(default=False, init=False, repr=False)

    @classmethod
    def create(cls, context: AcceptanceContext) -> InstalledWebShellWorkspace:
        catalog = _capture_runtime_catalog(context)
        temporary = installed_workspace_directory()
        root = Path(temporary.name).resolve()
        home = root / "home"
        catalog_root = root / "catalog"
        try:
            os.chmod(root, 0o700)
            home.mkdir(mode=0o700)
            catalog_root.mkdir(mode=0o700)
            _materialize_runtime_catalog(catalog_root, catalog.files)
            workspace = cls(
                _context=context,
                _temporary=temporary,
                root=root,
                home=home,
                catalog_root=catalog_root,
                _catalog=catalog,
                _root_identity=_directory_identity(root),
                _home_identity=_directory_identity(home),
                _catalog_identity=_directory_identity(catalog_root),
            )
            workspace.require_current()
            return workspace
        except BaseException:
            temporary.cleanup()
            raise

    def __repr__(self) -> str:
        return "InstalledWebShellWorkspace(root=<private>, home=<private>, catalog=<private>)"

    def require_current(self) -> None:
        if self._closed:
            raise WebShellAcceptanceError("installed Web Shell workspace is closed")
        _require_directory_identity(self.root, self._root_identity)
        _require_directory_identity(self.home, self._home_identity)
        _require_directory_identity(self.catalog_root, self._catalog_identity)
        current = _capture_runtime_catalog(self._context)
        if current != self._catalog:
            raise WebShellAcceptanceError("installed Web Shell pinned catalog changed")
        _require_catalog_current(self.catalog_root, self._catalog.files)

    def launch(self, *, development_registry_url: str | None = None) -> InstalledWebShell:
        self.require_current()
        if self._active is not None or self._retained_launchers or self._unresolved_launchers:
            raise WebShellAcceptanceError("installed Web Shell launch is already active")
        product = _start_installed_web_shell(
            self,
            development_registry_url=development_registry_url,
        )
        handoffs = (product.launch.command_handoff, product.launch.presenter_handoff)
        if any(handoff in self._used_handoffs for handoff in handoffs):
            with suppress(BaseException):
                product.close()
            raise WebShellAcceptanceError("installed Web Shell reused authority handoffs")
        self._used_handoffs.update(handoffs)
        self._last_origin = product.launch.origin
        self._active = product
        return product

    def prepare_ollama_agentic_profile(
        self,
        *,
        scripted_ollama_base_url: str | None = None,
    ) -> PreparedOllamaAgenticProfile:
        self.require_current()
        if (
            self._active is not None
            or self._retained_launchers
            or self._unresolved_launchers
            or self._prepared_profile is not None
        ):
            raise WebShellAcceptanceError("installed Web Shell profile setup is not available")
        python = self._context.installed_python
        if python is None:
            raise WebShellAcceptanceError("fresh installed Core custody is unavailable")
        try:
            profile = prepare_ollama_agentic_profile(
                python=python,
                home=self.home,
                catalog_root=self.catalog_root,
                private_root=self.root,
                environment=_closed_environment(
                    self.root,
                    development_registry_url=None,
                ),
                lock=self._context.lock,
                scripted_ollama_base_url=scripted_ollama_base_url,
            )
            self.require_current()
        except BaseException:
            with suppress(BaseException):
                self.close()
            raise
        self._prepared_profile = profile
        return profile

    def require_quiescent(self) -> LifecycleObservation:
        self.require_current()
        if self._active is not None or self._retained_launchers or self._unresolved_launchers:
            raise WebShellAcceptanceError("installed Web Shell launch is still active")
        for processes in self._settled_processes:
            require_supervised_processes_closed(processes)
        if self._last_origin is not None:
            _require_origin_closed(self._last_origin)
        return LifecycleObservation(orphan_child_count=0, orphan_listener_count=0)

    def close(self) -> None:
        if self._closed:
            return
        failure: BaseException | None = None
        if self._active is not None:
            try:
                self._active.close()
            except BaseException as exc:
                failure = exc
        for process in tuple(self._unresolved_launchers):
            try:
                processes = capture_supervised_processes(process.pid)
            except BaseException as exc:
                failure = exc if failure is None else failure
                continue
            if processes not in self._settled_processes:
                self._settled_processes.append(processes)
            self._retain_launcher(process)
            self._unresolved_launchers.remove(process)
        custody_closed = self._active is None and not self._unresolved_launchers
        retained_leaders = []
        for process in tuple(self._retained_launchers):
            try:
                retained_leaders.append((process, _stop_process(process)))
            except BaseException as exc:
                custody_closed = False
                failure = exc if failure is None else failure
        for processes in self._settled_processes:
            try:
                settle_supervised_processes(processes)
            except BaseException as exc:
                failure = exc if failure is None else failure
            try:
                require_supervised_processes_closed(processes)
            except BaseException as exc:
                custody_closed = False
                failure = exc if failure is None else failure
        for process, leader in retained_leaders:
            try:
                _finish_process(process, leader=leader)
            except BaseException as exc:
                failure = exc if failure is None else failure
            if process.returncode is None:
                custody_closed = False
            else:
                self._retained_launchers.remove(process)
        if self._retained_launchers or self._unresolved_launchers:
            custody_closed = False
        if self._last_origin is not None:
            try:
                _require_origin_closed(self._last_origin)
            except BaseException as exc:
                custody_closed = False
                failure = exc if failure is None else failure
        if not custody_closed:
            if failure is not None and not isinstance(failure, Exception):
                raise failure
            raise WebShellAcceptanceError("installed Web Shell workspace cleanup failed") from None
        self._closed = True
        self._used_handoffs.clear()
        self._prepared_profile = None
        self._last_origin = None
        self._settled_processes.clear()
        self._retained_launchers.clear()
        self._unresolved_launchers.clear()
        try:
            self._temporary.cleanup()
        except BaseException as exc:
            if failure is None:
                failure = exc
        if failure is not None:
            if not isinstance(failure, Exception):
                raise failure
            raise WebShellAcceptanceError("installed Web Shell workspace cleanup failed") from None

    def _release(self, product: InstalledWebShell) -> None:
        if self._active is product:
            self._active = None

    def _record_settlement(self, processes: SupervisedProcessSet) -> None:
        if processes not in self._settled_processes:
            self._settled_processes.append(processes)
        require_supervised_processes_closed(processes)

    def _retain_launcher(self, process: subprocess.Popen[bytes]) -> None:
        if process.returncode is None and process not in self._retained_launchers:
            self._retained_launchers.append(process)

    def _retain_unresolved_launcher(self, process: subprocess.Popen[bytes]) -> None:
        if process.returncode is None and process not in self._unresolved_launchers:
            self._unresolved_launchers.append(process)

    def __enter__(self) -> InstalledWebShellWorkspace:
        self.require_current()
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> bool:
        del exc, traceback
        if exc_type is None:
            self.close()
        else:
            with suppress(BaseException):
                self.close()
        return False


@contextmanager
def installed_web_shell_workspace(
    context: AcceptanceContext,
) -> Iterator[InstalledWebShellWorkspace]:
    workspace = InstalledWebShellWorkspace.create(context)
    try:
        yield workspace
    finally:
        workspace.close()


@contextmanager
def installed_web_shell(context: AcceptanceContext) -> Iterator[InstalledWebShell]:
    with (
        installed_web_shell_workspace(context) as workspace,
        workspace.launch() as product,
    ):
        yield product


def _start_installed_web_shell(
    workspace: InstalledWebShellWorkspace,
    *,
    development_registry_url: str | None,
) -> InstalledWebShell:
    context = workspace._context
    python = context.installed_python
    if python is None:
        raise WebShellAcceptanceError("fresh installed Core custody is unavailable")
    environment = _closed_environment(
        workspace.root, development_registry_url=development_registry_url
    )
    if workspace._last_origin is None and workspace._prepared_profile is None:
        initialize_installed_home(
            python, workspace.home, private_root=workspace.root, environment=environment
        )
    options = (
        "--shell-artifact",
        str(context.spec.shell_archive),
        "--shell-compatibility",
        str(context.spec.shell_compatibility),
        "--expected-shell-compatibility-sha256",
        context.spec.expected_shell_compatibility_sha256,
        "--core-compatibility-lock",
        str(context.spec.compatibility_lock),
        "--core-wheel",
        str(context.spec.core_wheel),
        "--integration-contract",
        str(context.spec.integration_contract),
        "--plugin-source-root",
        str(workspace.catalog_root),
        "--home",
        str(workspace.home),
    )
    process: subprocess.Popen[bytes] | None = None
    supervised: SupervisedProcessSet | None = None
    leader = None
    try:
        _require_process_support()
        read_descriptor, write_descriptor = os.pipe()
        with os.fdopen(read_descriptor, "rb") as handoffs:
            try:
                command = (
                    str(python),
                    "-I",
                    "-B",
                    str(Path(__file__).with_name("installed_browser.py")),
                    str(write_descriptor),
                    workspace._last_origin or "-",
                    *options,
                )
                process = subprocess.Popen(
                    command,
                    close_fds=True,
                    pass_fds=(write_descriptor,),
                    cwd="/",
                    env=environment,
                    start_new_session=True,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            finally:
                os.close(write_descriptor)
            launch_line = _read_launch_line(process, stream=handoffs)
        supervised = capture_supervised_processes(process.pid)
        launch = TrustedLaunch.parse(launch_line)
        if process.stdout is not None:
            process.stdout.close()
        return InstalledWebShell(
            process=process,
            launch=launch,
            _workspace=workspace,
            _supervised=supervised,
        )
    except BaseException:
        if process is not None and supervised is None:
            with suppress(BaseException):
                supervised = capture_supervised_processes(process.pid)
            if supervised is None:
                workspace._retain_unresolved_launcher(process)
                raise
        if process is not None:
            try:
                leader = _stop_process(process)
            except BaseException:
                workspace._retain_launcher(process)
        if supervised is not None:
            with suppress(BaseException):
                settle_supervised_processes(supervised)
            with suppress(BaseException):
                workspace._record_settlement(supervised)
        if process is not None and leader is not None:
            try:
                _finish_process(process, leader=leader)
            except BaseException:
                workspace._retain_launcher(process)
        raise


def _capture_runtime_catalog(context: AcceptanceContext) -> _RuntimeCatalogSnapshot:
    expected_roles = tuple(contract.role for contract in ROLE_CONTRACTS)
    if tuple(_CONTEXT_ROLE_BY_RELEASE_ROLE) != expected_roles or set(
        context.spec.repositories
    ) != set(_CONTEXT_ROLE_BY_RELEASE_ROLE.values()):
        raise WebShellAcceptanceError("installed Web Shell repository roles are incomplete")
    release = context.lock.get("release")
    if isinstance(release, dict) and release.get("version") == "0.1.0":
        try:
            return _capture_stable_runtime_catalog(context)
        except (
            ReleaseValidationError,
            CompatibilityLockError,
            PluginSourceReleaseError,
            OSError,
        ) as exc:
            raise WebShellAcceptanceError(
                "installed Web Shell stable catalog capture failed"
            ) from exc
    repositories: list[PluginSourceRepository] = []
    for contract in ROLE_CONTRACTS:
        context_role = _CONTEXT_ROLE_BY_RELEASE_ROLE[contract.role]
        root = _canonical_plugin_repository(context.spec.repositories[context_role])
        coordinate = context.source_pins.get(contract.role)
        if type(coordinate) is not dict:
            raise WebShellAcceptanceError("installed Web Shell source pin is unavailable")
        repository_id = coordinate.get("repository_id")
        commit = coordinate.get("commit")
        try:
            source_pin = SourcePin.parse(contract.role, coordinate)
            root = source_pin.repository_root(root)
            repositories.append(
                PluginSourceRepository(
                    role=contract.role,
                    repository_id=repository_id,
                    root=root,
                    commit=commit,
                    source_subpath=source_pin.source_subpath,
                )
            )
        except (PluginSourceReleaseError, ReleaseValidationError, OSError) as exc:
            raise WebShellAcceptanceError("installed Web Shell source pin is invalid") from exc
    try:
        captures = capture_repositories(
            tuple(repositories),
            compatibility_lock=context.lock,
        )
    except PluginSourceReleaseError as exc:
        raise WebShellAcceptanceError("installed Web Shell catalog capture failed") from exc
    if tuple(capture.contract for capture in captures) != ROLE_CONTRACTS:
        raise WebShellAcceptanceError("installed Web Shell catalog role order changed")
    files = tuple(file for capture in captures for file in capture.catalog_files)
    if len({file.relative for file in files}) != len(files):
        raise WebShellAcceptanceError("installed Web Shell catalog paths collide")
    return _RuntimeCatalogSnapshot(
        coordinates=tuple(
            (
                repository.role,
                repository.root,
                repository.repository_id,
                repository.commit,
                repository.source_subpath,
            )
            for repository in repositories
        ),
        plugin_ids=tuple(capture.contract.plugin_id for capture in captures),
        tree_digests=tuple(capture.catalog_tree_sha256 for capture in captures),
        files=tuple(sorted(files, key=lambda file: file.relative)),
    )


def _capture_stable_runtime_catalog(context: AcceptanceContext) -> _RuntimeCatalogSnapshot:
    projects = {"core": (_CORE_REPOSITORY_ROOT, context.spec.runtime_pin)}
    for role, name in _CONTEXT_ROLE_BY_RELEASE_ROLE.items():
        coordinate = SourcePin.parse(role, context.source_pins.get(role))
        projects[role] = (
            _canonical_plugin_repository(context.spec.repositories[name]),
            coordinate.commit,
        )
    repositories = git_capture.exact_clean_repositories(projects)
    pins = {role: repository.source_pin.as_dict() for role, repository in repositories.items()}
    if pins != context.source_pins or pins != context.lock.get("source_pins"):
        raise WebShellAcceptanceError("installed Web Shell stable repository coordinates changed")

    supplemental = {
        "scheduler.local": LOCAL_SCHEDULER_PLUGIN_ID,
        "relevance.local_vector": LOCAL_RELEVANCE_PLUGIN_ID,
    }
    with tempfile.TemporaryDirectory(prefix="branespace-web-shell-catalog-") as temporary:
        stage = Path(temporary).resolve()
        retained: dict[Path, git_capture.PinnedFile] = {}
        captured = git_capture.capture_catalogs(
            repositories, workspace=stage, retained_files=retained
        )
        if (captured.catalogs, captured.plugins, captured.sidecars) != (
            context.lock.get("catalogs"),
            context.lock.get("plugins"),
            context.lock.get("provider_sidecars"),
        ):
            raise WebShellAcceptanceError(
                "installed Web Shell stable catalog differs from the compatibility lock"
            )
        # These local foundations come from the same exact plugin checkout as
        # the locked Agentic Engine and Compaction, and are required by onboarding.
        for directory, plugin_id in supplemental.items():
            git_capture._capture_plugin(
                replace(repositories["agentic_engine"], source_subpath=directory),
                source_root=PurePosixPath("."),
                destination=stage / "onboarding" / directory,
                expected_id=plugin_id,
                retained_files=retained,
            )
        with BoundPrivateTree.open(stage, max_files=MAX_RELEASE_FILES) as tree:
            snapshot = tree.snapshot()
            if snapshot.file_bytes() != {
                path.relative_to(stage).as_posix(): source.contents
                for path, source in retained.items()
            }:
                raise WebShellAcceptanceError("installed Web Shell staged catalog differs from Git")
            files = [
                CapturedFile(
                    path.relative_to(stage).as_posix().split("/", 1)[1],
                    0o755 if source.executable else 0o644,
                    source.contents,
                )
                for path, source in retained.items()
            ]
            tree.assert_current(snapshot)
    if len({file.relative for file in files}) != len(files):
        raise WebShellAcceptanceError("installed Web Shell catalog paths collide")
    if git_capture.exact_clean_repositories(projects) != repositories:
        raise WebShellAcceptanceError(
            "installed Web Shell stable repositories changed during capture"
        )
    return _RuntimeCatalogSnapshot(
        coordinates=tuple(
            (role, r.root, r.repository_id, r.commit, r.source_subpath)
            for role, r in repositories.items()
        ),
        plugin_ids=(
            *(plugin_id for _directory, plugin_id in CORE_STEWARD_LAYOUT),
            *(record["plugin_id"] for record in captured.plugins.values()),
            *supplemental.values(),
        ),
        tree_digests=tuple(captured.catalogs[role]["tree_sha256"] for role in repositories),
        files=tuple(sorted(files, key=lambda file: file.relative)),
    )


def _canonical_plugin_repository(path: Path) -> Path:
    if not isinstance(path, Path) or not path.is_absolute():
        raise WebShellAcceptanceError("installed Web Shell plugin repository is invalid")
    try:
        before = path.lstat()
        resolved = path.resolve(strict=True)
    except OSError as exc:
        raise WebShellAcceptanceError(
            "installed Web Shell plugin repository is unavailable"
        ) from exc
    if (
        resolved != path
        or stat.S_ISLNK(before.st_mode)
        or not stat.S_ISDIR(before.st_mode)
        or path == _CORE_REPOSITORY_ROOT
        or _CORE_REPOSITORY_ROOT in path.parents
    ):
        raise WebShellAcceptanceError("installed Web Shell plugin repository is invalid")
    return resolved


def _materialize_runtime_catalog(root: Path, files: tuple[CapturedFile, ...]) -> None:
    for file in files:
        destination = root.joinpath(*file.relative.split("/"))
        if root not in destination.parents:
            raise WebShellAcceptanceError("installed Web Shell catalog path escaped")
        _ensure_private_directories(root, destination.parent)
        descriptor = -1
        try:
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
            flags |= getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
            descriptor = os.open(destination, flags, file.mode)
            os.fchmod(descriptor, file.mode)
            view = memoryview(file.contents)
            while view:
                written = os.write(descriptor, view)
                if written <= 0:
                    raise WebShellAcceptanceError(
                        "installed Web Shell catalog write made no progress"
                    )
                view = view[written:]
            os.fsync(descriptor)
        finally:
            if descriptor >= 0:
                os.close(descriptor)


def _ensure_private_directories(root: Path, parent: Path) -> None:
    current = root
    relative = parent.relative_to(root)
    for part in relative.parts:
        current /= part
        with suppress(FileExistsError):
            current.mkdir(mode=0o700)
        _directory_identity(current)


def _require_catalog_current(root: Path, files: tuple[CapturedFile, ...]) -> None:
    expected_files = {root.joinpath(*file.relative.split("/")): file for file in files}
    expected_directories = {root}
    for path in expected_files:
        parent = path.parent
        while parent != root:
            expected_directories.add(parent)
            parent = parent.parent
    observed_files: set[Path] = set()
    observed_directories: set[Path] = set()
    for path in root.rglob("*"):
        status = path.lstat()
        if stat.S_ISDIR(status.st_mode) and not stat.S_ISLNK(status.st_mode):
            observed_directories.add(path)
            if stat.S_IMODE(status.st_mode) != 0o700:
                raise WebShellAcceptanceError("installed Web Shell catalog directory changed")
            continue
        observed_files.add(path)
        expected = expected_files.get(path)
        if (
            expected is None
            or not stat.S_ISREG(status.st_mode)
            or stat.S_ISLNK(status.st_mode)
            or status.st_nlink != 1
            or stat.S_IMODE(status.st_mode) != expected.mode
        ):
            raise WebShellAcceptanceError("installed Web Shell catalog file changed")
        if _read_catalog_file(path, status) != expected.contents:
            raise WebShellAcceptanceError("installed Web Shell catalog file changed")
    if observed_files != set(expected_files) or observed_directories != (
        expected_directories - {root}
    ):
        raise WebShellAcceptanceError("installed Web Shell catalog inventory changed")


def _read_catalog_file(path: Path, before: os.stat_result) -> bytes:
    descriptor = -1
    try:
        flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
        descriptor = os.open(path, flags)
        opened = os.fstat(descriptor)
        chunks: list[bytes] = []
        remaining = opened.st_size
        while remaining:
            chunk = os.read(descriptor, min(remaining, 1024 * 1024))
            if not chunk:
                raise WebShellAcceptanceError("installed Web Shell catalog read ended early")
            chunks.append(chunk)
            remaining -= len(chunk)
        after = os.fstat(descriptor)
        named = path.lstat()
        identities = {
            (item.st_dev, item.st_ino, item.st_size, item.st_mtime_ns, item.st_ctime_ns)
            for item in (before, opened, after, named)
        }
        if len(identities) != 1:
            raise WebShellAcceptanceError("installed Web Shell catalog file changed")
        return b"".join(chunks)
    except OSError as exc:
        raise WebShellAcceptanceError("installed Web Shell catalog file is unavailable") from exc
    finally:
        if descriptor >= 0:
            os.close(descriptor)


def _directory_identity(path: Path) -> tuple[int, int]:
    status = path.lstat()
    if (
        not stat.S_ISDIR(status.st_mode)
        or stat.S_ISLNK(status.st_mode)
        or status.st_uid != os.geteuid()
        or stat.S_IMODE(status.st_mode) != 0o700
    ):
        raise WebShellAcceptanceError("installed Web Shell private directory is unsafe")
    return status.st_dev, status.st_ino


def _require_directory_identity(path: Path, identity: tuple[int, int]) -> None:
    try:
        observed = _directory_identity(path)
    except OSError as exc:
        raise WebShellAcceptanceError("installed Web Shell private directory changed") from exc
    if observed != identity:
        raise WebShellAcceptanceError("installed Web Shell private directory changed")
