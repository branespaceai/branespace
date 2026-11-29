"""Ephemeral, single-consumer delivery to one reviewed workspace document."""

from threading import Condition
from time import monotonic
from uuid import uuid4

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.tools.agent.values.primitives import require_correlation_id

APP_DOCUMENT_OPERATION_EVENT = "core.agent.app_document.operation.v1"
APP_DOCUMENT_OPERATION_SOURCE = "core.agent.app_document"


class AppDocumentUnavailable(ValueError):
    pass


class AppPreviewOutcomeUnknown(RuntimeError):
    pass


class LiveDocumentGrant:
    """Held only by the authenticated Shell and its admitted Run. Never persist a port or draft."""

    def __init__(self, *, review, tools, revalidate):
        self.id = str(uuid4())
        self.review = review
        self.tools = {tool.operation: tool for tool in tools}
        self._revalidate = revalidate
        self._condition = Condition()
        self._closed = False
        self._run = None
        self._call = self._reply = None
        self._delivered = False
        self._expired_read = None
        self._revision = self._preview = None
        self._heartbeat = monotonic()

    def require_open(self):
        with self._condition:
            if self._closed or monotonic() - self._heartbeat > 35:
                raise AppDocumentUnavailable("Reconnect the open document.")

    def require_current(self):
        self.require_open()
        if self._revalidate() != tuple(self.tools.values()):
            self.close()
            raise AppDocumentUnavailable(
                "The app's declared tools changed. Reconnect the document."
            )
        self.require_open()

    def claim(self, run_id):
        with self._condition:
            self.require_open()
            if self._run is not None:
                raise AppDocumentUnavailable("This document is already in use.")
            self._run = require_correlation_id(run_id)
            self._revision = None

    def release(self, run_id):
        with self._condition:
            if self._run == run_id:
                self._run = self._revision = None
                self._condition.notify_all()

    def close(self):
        with self._condition:
            self._closed = True
            self._condition.notify_all()

    def poll(self):
        with self._condition:
            self.require_open()
            self._heartbeat = monotonic()
            self._condition.wait_for(
                lambda: self._closed or (self._call and not self._delivered), 8
            )
            self.require_open()
            self._heartbeat = monotonic()
            if self._call is None or self._delivered:
                return None
            self._delivered = True
            return dict(self._call)

    def reply(self, call_id, response):
        with self._condition:
            self.require_open()
            if self._expired_read is not None and call_id == self._expired_read:
                # Let the single Shell pump resume polling. Discard this late
                # read without publishing its contents or changing a later call.
                self._expired_read = None
                return
            if (
                not self._delivered
                or self._reply is not None
                or not self._call
                or self._call["id"] != call_id
            ):
                raise AppDocumentUnavailable("That document request has expired.")
            self._reply = dict(response)
            self._condition.notify_all()

    def invoke(self, run_id, operation, arguments):
        self.require_current()
        tool = self.tools[operation]
        payload = canonical_json_bytes(arguments).decode()
        tool.request.parse_arguments(payload)
        if len(payload.encode()) > 65_536:
            raise AppDocumentUnavailable("The document request is too large.")
        with self._condition:
            self.require_open()
            if self._run != run_id or self._call is not None:
                raise AppDocumentUnavailable("The document request is out of order.")
            if operation == "propose" and self._revision is None:
                return {
                    "status": "invalid",
                    "reason": "Read the current document before proposing a change.",
                }
            call_id = str(uuid4())
            self._call = {
                "id": call_id,
                "operation": operation,
                "payload": payload,
                "revision": self._revision if operation == "propose" else None,
                "replaces": self._preview if operation == "propose" else None,
            }
            self._condition.notify_all()
            try:
                self._condition.wait_for(lambda: self._closed or self._reply is not None, 15)
                reply = self._reply
                if self._closed or reply is None:
                    if not self._closed and operation == "describe":
                        self._revision = None
                        if self._delivered:
                            self._expired_read = call_id
                        return {"status": "unavailable"}
                    if operation == "propose" and self._delivered:
                        self.close()
                        raise AppPreviewOutcomeUnknown(
                            "The window closed before confirming the preview."
                        )
                    raise AppDocumentUnavailable("The document stopped responding.")
                status = reply.get("status")
                if status == "described" and operation == "describe":
                    revision, preview = reply["revision"], reply["preview_id"]
                    if not isinstance(revision, str) or not 0 < len(revision.encode()) <= 128:
                        raise ValueError
                    if preview is not None:
                        require_correlation_id(preview)
                    data = tool.response.parse_arguments(reply["payload"])
                    self._revision, self._preview = revision, preview
                    return {"status": status, "document": data}
                if (
                    status == "previewed"
                    and operation == "propose"
                    and reply.get("preview_id") == call_id
                    and reply.get("revision") == self._revision
                ):
                    tool.response.parse_arguments('{"status":"previewed"}')
                    self._preview = call_id
                    return {"status": status}
                if status == "invalid" and operation == "propose":
                    reason = reply["reason"]
                    if isinstance(reason, str) and 0 < len(reason.encode()) <= 512:
                        return {"status": status, "reason": reason}
                if status == "stale":
                    self._revision = None
                    return {"status": status, "reason": "Read the open document again."}
                if operation == "describe" and status == "unavailable":
                    self._revision = None
                    return {"status": status}
                if operation == "propose" and status != "unavailable":
                    self.close()
                    raise AppPreviewOutcomeUnknown("The preview could not be confirmed.")
                raise AppDocumentUnavailable("The document is unavailable.")
            except (TypeError, KeyError, ValueError) as error:
                if (
                    operation == "propose"
                    and self._delivered
                    and not isinstance(error, AppDocumentUnavailable)
                ):
                    self.close()
                    raise AppPreviewOutcomeUnknown(
                        "The window did not confirm the preview."
                    ) from None
                raise
            finally:
                self._call = self._reply = None
                self._delivered = False
                self._condition.notify_all()
