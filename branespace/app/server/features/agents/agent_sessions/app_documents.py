"""Presenter-owned attachment review and bounded delivery for workspace documents."""

import hmac
from contextlib import contextmanager
from threading import RLock
from time import monotonic
from uuid import uuid4

from branespace.app.services.agents.sessions.context.app_conversation import (
    AppConversationOwner,
    WorkspaceConversationMismatch,
)
from branespace.app.services.agents.sessions.context.app_history import (
    digest,
    function_recipients,
    is_protected,
    missing_recipients,
    record_review,
)
from branespace.app.services.agents.sessions.lifecycle.command_support import (
    _require_source_contract,
)
from branespace.app.services.agents.sessions.runtime.function_tool_preparation import (
    FunctionToolRunRolesUnavailable,
    prepare_function_tool_web_roles,
)
from branespace.app.services.extensions.views.agent_tools import prepare_app_document_tools
from branespace.app.services.extensions.views.catalog import resolve_activated_plugin_view_type
from branespace.app.services.extensions.views.live_document import LiveDocumentGrant
from branespace.kernel.domain.tools.agent.authority.scopes import UNIFIED_FUNCTION_TOOLS_PROFILE
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.surfaces.http.features.agents.agent_sessions.function_tool_contracts import (
    WorkspaceReviewStorageUnavailable,
)

_DOMAIN = b"core.workspace.app_recipient_review.v1\0"


class WorkspaceDocuments:
    def __init__(self, endpoint, provider):
        self.owner, self.provider = endpoint, provider
        self.lock = RLock()
        self.reviews, self.grants = {}, {}
        self.windows = {}

    def _expire(self):
        now = monotonic()
        self.reviews = {k: v for k, v in self.reviews.items() if now < v[0]}
        for k, (_, grant) in tuple(self.grants.items()):
            try:
                grant.require_open()
            except ValueError:
                grant.close()
                del self.grants[k]

    def open_conversation(self, *, document, **surface):
        surface = self.owner.require_surface(**surface)
        c = self.owner._configuration
        view = resolve_activated_plugin_view_type(
            app_home=c["home"],
            plugin_source_roots=c["plugin_source_roots"],
            storage_provider=self.provider,
            **document["coordinate"],
        )
        if view.bridge_version != 6 or view.agent_access is None:
            raise WorkspaceConversationMismatch()
        _require_source_contract(plugin_source_roots=c["plugin_source_roots"])
        owner = AppConversationOwner.for_document(surface, document)
        with self.lock:
            registry = self.owner._presenters
            with registry._lock:
                now = registry._utc_snapshot()
                for key, (_, expired_session, presenter) in tuple(self.windows.items()):
                    if registry._live_record(presenter, now=now) is None:
                        self._discard(expired_session)
                        del self.windows[key]
            current = self.windows.get(owner.window)
            replacing = current is not None and current[0] != owner
            if replacing and current[0].epoch >= owner.epoch:
                raise WorkspaceConversationMismatch()
            with self.provider.session() as session, session.transaction() as scope:
                if replacing:
                    current[0].retire(session, scope, current[1])
                result = owner.open(
                    session,
                    scope,
                    authority_scope=surface["authority_scope"],
                    app=view.title,
                    label=document["label"],
                )
            if replacing:
                self._discard(current[1])
            self.windows[owner.window] = (
                owner,
                result["session_id"],
                surface["presenter_session_id"],
            )
            return result

    def _require_window(self, owner, conversation):
        with self.lock:
            current = self.windows.get(owner.window)
            if current is None or current[:2] != (owner, conversation):
                raise WorkspaceConversationMismatch()

    def _discard(self, conversation):
        for key, (_, identity, *_) in tuple(self.reviews.items()):
            if identity[0] == conversation:
                del self.reviews[key]
        for key, (identity, grant) in tuple(self.grants.items()):
            if identity[0] == conversation:
                grant.close()
                del self.grants[key]

    def _tools(self, coordinate):
        c = self.owner._configuration
        return prepare_app_document_tools(
            app_home=c["home"],
            plugin_source_roots=c["plugin_source_roots"],
            storage_provider=self.provider,
            coordinate=coordinate,
        )

    @contextmanager
    def _roles(self, surface, selection):
        from branespace.surfaces.http.features.agents.agent_sessions.function_tool_contracts import (
            WorkspaceProfileUnavailable,
        )

        c = self.owner._configuration
        manager = prepare_function_tool_web_roles(
            home=c["home"],
            plugin_source_roots=c["plugin_source_roots"],
            mounted_runtime=c["mounted_runtime"],
            remote_catalog=c["remote_catalog"],
            presenter_registry=c["presenter_registry"],
            shell_origin=surface["shell_origin"],
            verified_authority_scope=surface["authority_scope"],
            presenter_session_id=surface["presenter_session_id"],
            predicate_count=1,
            **selection,
        )

        try:
            with manager as roles:
                if roles.binding.payload["execution_profile"] != UNIFIED_FUNCTION_TOOLS_PROFILE:
                    raise WorkspaceProfileUnavailable()
                yield roles
        except FunctionToolRunRolesUnavailable:
            raise WorkspaceProfileUnavailable() from None

    @contextmanager
    def _history_snapshot(self):
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            yield session

    def require_history(self, session_id, surface, preset, revision, allowance, lifetime):
        from branespace.surfaces.http.features.agents.agent_sessions.function_tool_contracts import (
            AppHistoryReviewNeeded,
        )

        with self._history_snapshot() as session:
            if not is_protected(session, session_id):
                return
        selection = dict(
            preset_id=preset,
            expected_revision=revision,
            computer_allowance=allowance,
            delegation_lifetime_seconds=lifetime,
        )
        with self._roles(surface, selection) as roles, self._history_snapshot() as session:
            if missing_recipients(
                session,
                session_id,
                function_recipients(session, roles.binding, roles.memory, roles.profile),
            ):
                raise AppHistoryReviewNeeded()

    def action(self, *, session_id, action, data, **surface):
        surface = self.owner.require_surface(**surface)
        identity = (
            session_id,
            surface["presenter_session_id"],
            surface["authority_scope"],
            surface["shell_origin"],
        )
        if action == "retire":
            owner = AppConversationOwner.for_document(surface, data["document"])
            with self.lock:
                with self.provider.session() as session, session.transaction() as scope:
                    owner.retire(session, scope, session_id)
                current = self.windows.get(owner.window)
                if current is not None and current[:2] == (owner, session_id):
                    del self.windows[owner.window]
                self._discard(session_id)
            return {}
        if action == "review":
            window = data.get("document")
            owner = AppConversationOwner.for_document(surface, window) if window else None
            if owner is not None:
                self._require_window(owner, session_id)
            if window is None:
                with self._history_snapshot() as session:
                    if not is_protected(session, session_id):
                        return {"review": None}
            tools = () if window is None else self._tools(window["coordinate"])
            selection = {
                key: data[key]
                for key in (
                    "preset_id",
                    "expected_revision",
                    "computer_allowance",
                    "delegation_lifetime_seconds",
                )
            }
            with self._roles(surface, selection) as roles, self._history_snapshot() as session:
                recipients = function_recipients(
                    session, roles.binding, roles.memory, roles.profile
                )
                new = missing_recipients(session, session_id, recipients)
            if window is None and not new:
                return {"review": None}
            review_id = str(uuid4())
            rendering = {
                "review_id": review_id,
                "conversation": session_id,
                "profile": selection["preset_id"],
                "revision": selection["expected_revision"],
                "document": window,
                "recipients": [r.label for r in recipients],
                "new_recipients": [r.label for r in new],
            }
            fingerprint = digest(rendering)
            with self.lock:
                self._expire()
                if len(self.reviews) >= 64:
                    raise ValueError("Close unused review windows.")
                if owner is not None:
                    self._require_window(owner, session_id)
                self.reviews[review_id] = (
                    monotonic() + 120,
                    identity,
                    selection,
                    rendering,
                    fingerprint,
                    recipients,
                    tools,
                )
            return {"review": rendering, "fingerprint": fingerprint}
        if action == "accept":
            with self.lock:
                self._expire()
                item = self.reviews.get(data["review_id"])
                if item is None:
                    raise ValueError("Review expired.")
                if item[1] != identity:
                    raise WorkspaceConversationMismatch()
                _, _, selection, rendering, fingerprint, recipients, tools = item
                registry = self.owner._presenters
                with registry._lock:
                    record = registry._live_record(identity[1], now=registry._utc_snapshot())
                    if (
                        record is None
                        or not registry._presenter_authority_is_active(record.binding)
                        or not hmac.compare_digest(
                            hmac.digest(
                                bytes(record.key), _DOMAIN + fingerprint.encode(), "sha256"
                            ).hex(),
                            data["signature"],
                        )
                    ):
                        raise ValueError("Review signature is invalid.")
                del self.reviews[data["review_id"]]
            window = rendering["document"]
            owner = AppConversationOwner.for_document(surface, window) if window else None
            if owner is not None:
                self._require_window(owner, session_id)
                self._tools(window["coordinate"])
            with self._roles(surface, selection) as roles, self.lock:
                if owner is not None:
                    self._require_window(owner, session_id)
                    self._expire()
                    if len(self.grants) >= 32 and not any(
                        i == identity for i, _ in self.grants.values()
                    ):
                        raise ValueError("Too many attached documents.")
                try:
                    with self.provider.session() as session, session.transaction() as scope:
                        if (
                            function_recipients(session, roles.binding, roles.memory, roles.profile)
                            != recipients
                        ):
                            raise ValueError("Recipients changed. Review the new recipients.")
                        record_review(session, scope, session_id, recipients, owner=owner)
                except ConversationStorageError:
                    raise WorkspaceReviewStorageUnavailable() from None
                if window is None:
                    return {"grant": None}

                def revalidate():
                    self.owner.require_surface(**surface)
                    self._require_window(owner, session_id)
                    return self._tools(window["coordinate"])

                grant = LiveDocumentGrant(
                    review={**rendering, "recipients": tuple(r.identity for r in recipients)},
                    tools=tools,
                    revalidate=revalidate,
                )
                for k, (previous_identity, previous) in tuple(self.grants.items()):
                    if identity == previous_identity:
                        previous.close()
                        del self.grants[k]
                self.grants[grant.id] = (identity, grant)
                return {"grant": grant.id}
        grant = self.get(data["grant"], identity)
        if action == "poll":
            return {"call": grant.poll()}
        if action == "reply":
            grant.reply(data["call_id"], data["reply"])
        elif action == "close":
            grant.close()
        else:
            raise ValueError("Unknown document action.")
        return {}

    def get(self, grant_id, identity):
        with self.lock:
            self._expire()
            current = self.grants.get(grant_id)
            if current is None or current[0] != identity:
                raise ValueError("Connect this document again.")
            return current[1]

    def close(self):
        with self.lock:
            for _, grant in self.grants.values():
                grant.close()
            self.grants.clear()
            self.reviews.clear()
            self.windows.clear()
