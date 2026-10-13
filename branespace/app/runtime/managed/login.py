"""One external-browser login with a private, bounded loopback callback."""

from __future__ import annotations

import ipaddress
import socket
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

from branespace.app.services.governance.managed_access.config import (
    ManagedAuthenticationError,
    OidcClientConfiguration,
)
from branespace.app.services.governance.managed_access.identity import CompletedOidcLogin
from branespace.app.services.governance.managed_access.oidc import OidcRelyingClient


class NativeManagedLogin:
    """Listener custody precedes browser launch; Core retains token custody.

    The registered callback uses an explicit numeric loopback host and port.
    This first profile neither registers clients nor persists login credentials.
    Restart/close invalidates the pending login and requires a new ceremony.
    """

    def __init__(self, configuration: OidcClientConfiguration) -> None:
        callback = urlsplit(configuration.redirect_uri)
        try:
            address = ipaddress.ip_address(callback.hostname or "")
            valid = address.is_loopback and callback.scheme == "http" and callback.port is not None
        except ValueError:
            valid = False
        if not valid or not callback.path or callback.query or callback.fragment:
            raise ManagedAuthenticationError("Native login needs an explicit loopback callback.")
        self.configuration = configuration
        self._address_family = socket.AF_INET6 if address.version == 6 else socket.AF_INET
        self._callback = callback
        self._client = OidcRelyingClient(configuration)
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._completed = threading.Event()
        self._lock = threading.Lock()
        self._result: CompletedOidcLogin | None = None
        self._closed = False
        self._started = False
        self._launched = False

    def __enter__(self) -> NativeManagedLogin:
        if self._started or self._closed:
            raise ManagedAuthenticationError("This native login is no longer available.")
        owner = self

        class CallbackHandler(BaseHTTPRequestHandler):
            def setup(self):
                super().setup()
                self.connection.settimeout(3)

            def log_message(self, _format, *_arguments):
                # Request targets contain OAuth codes/state; never log them.
                return

            def do_GET(self):
                if (
                    len(self.path) > 8192
                    or self.headers.get_all("Host") != [owner._callback.netloc]
                    or urlsplit(self.path).path != owner._callback.path
                    or not self.path.startswith(owner._callback.path + "?")
                ):
                    self.reply(400, "Invalid sign-in callback.")
                    return
                with owner._lock:
                    if owner._closed or owner._result is not None:
                        self.reply(400, "This sign-in attempt is no longer available.")
                        return
                # The protocol owner atomically consumes state before exchange.
                # Cancellation must not wait for an issuer's network response.
                try:
                    result = owner._client.complete(
                        owner.configuration.redirect_uri + "?" + self.path.split("?", 1)[1]
                    )
                except ManagedAuthenticationError:
                    self.reply(400, "Sign-in did not complete. Return to Branespace.")
                    return
                with owner._lock:
                    if owner._closed:
                        self.reply(400, "This sign-in attempt is no longer available.")
                        return
                    owner._result = result
                    owner._completed.set()
                    self.reply(200, "Sign-in complete. You can return to Branespace.")

            def reply(self, status, message):
                body = message.encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header(
                    "Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'"
                )
                self.end_headers()
                self.wfile.write(body)

        class CallbackServer(ThreadingHTTPServer):
            address_family = owner._address_family
            daemon_threads = True
            # Reopen the registered callback after a completed ceremony whose
            # sockets remain in TIME_WAIT. No SO_REUSEPORT: an active listener
            # still owns this exact numeric loopback address exclusively.
            allow_reuse_address = True
            request_queue_size = 4
            slots = threading.BoundedSemaphore(4)

            def process_request(self, request, client_address):
                if not self.slots.acquire(blocking=False):
                    self.shutdown_request(request)
                    return
                try:
                    super().process_request(request, client_address)
                except BaseException:
                    self.slots.release()
                    raise

            def process_request_thread(self, request, client_address):
                try:
                    super().process_request_thread(request, client_address)
                finally:
                    self.slots.release()

            def handle_error(self, request, client_address):
                # A disconnected callback peer is not useful credential evidence.
                return

        try:
            self._server = CallbackServer(
                (self._callback.hostname, self._callback.port), CallbackHandler
            )
            self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
            self._thread.start()
            self._started = True
        except OSError:
            self.close()
            raise ManagedAuthenticationError(
                "The registered login callback is unavailable."
            ) from None
        return self

    def open_browser(self, opener=webbrowser.open) -> None:
        if not self._started or self._closed or self._launched:
            raise ManagedAuthenticationError("Native login listener is unavailable.")
        self._launched = True
        challenge = self._client.begin()
        if self._closed:
            raise ManagedAuthenticationError("Native sign-in was cancelled.")
        try:
            opened = opener(challenge.authorization_url)
        except Exception:
            opened = False
        if not opened:
            raise ManagedAuthenticationError("Unable to open the external sign-in browser.")

    def wait(self) -> CompletedOidcLogin:
        if not self._started or self._closed:
            raise ManagedAuthenticationError("Native login listener is unavailable.")
        if not self._completed.wait(self.configuration.login_timeout_seconds):
            raise ManagedAuthenticationError("Native sign-in timed out; start a new login.")
        with self._lock:
            if self._closed or self._result is None:
                raise ManagedAuthenticationError("Native sign-in was cancelled.")
            return self._result

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._result = None
            self._completed.set()
        self._client.close()
        if self._server is not None:
            if self._thread is not None and self._thread.is_alive():
                self._server.shutdown()
            self._server.server_close()
        if self._thread is not None:
            self._thread.join(timeout=5)

    def __exit__(self, *_arguments) -> None:
        self.close()
