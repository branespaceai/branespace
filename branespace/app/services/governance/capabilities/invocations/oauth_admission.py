"""One host-created direct invocation, consumed before credential maintenance."""

from threading import Lock

from branespace.plugin_api.runtime.connection_authorization_v1._private import _PrivateValue


class DirectOAuthAdmission(_PrivateValue):
    def __init__(self, request, runtime):
        self._request, self._runtime = request, runtime
        self._lock, self._consumed = Lock(), False

    def consume(self, request, runtime):
        with self._lock:
            if self._consumed or request is not self._request or runtime is not self._runtime:
                raise ValueError("oauth_direct_admission_unavailable")
            self._consumed = True
