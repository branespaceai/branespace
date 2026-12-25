from __future__ import annotations

import asyncio
import errno
import socket
import threading
import unittest
from unittest.mock import DEFAULT, Mock, patch

from branespace.app.server.application.retained_listener import RetainedListenerServer


class RetainedListenerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.listener = socket.socket()
        self.listener.bind(("127.0.0.1", 0))
        self.addCleanup(self.listener.close)
        self.loop = asyncio.get_running_loop()
        self.server = RetainedListenerServer(self.listener, asyncio.Protocol)
        self.addAsyncCleanup(self._settle)

    async def _settle(self) -> None:
        self.server.close()
        await self.server.wait_closed()

    async def _connect(self) -> socket.socket:
        peer = socket.socket()
        peer.setblocking(False)
        self.addCleanup(peer.close)
        await self.loop.sock_connect(peer, self.listener.getsockname())
        return peer

    async def test_close_joins_pending_wait_and_preserves_listener(self) -> None:
        waiting = threading.Event()
        original_wait = self.server._wait_readable

        def wait(timeout):
            if timeout:
                waiting.set()
            return original_wait(timeout)

        with patch.object(self.server, "_wait_readable", wait):
            await self.server.start(backlog=16)
            async with asyncio.timeout(2):
                while not waiting.is_set():
                    await asyncio.sleep(0.001)
            await self._settle()
        self.assertIsNone(self.server.failure)
        self.assertFalse(any(thread.is_alive() for thread in self.server._pool._threads))
        self.assertGreaterEqual(self.listener.fileno(), 0)
        await self._connect()
        accepted, _ = self.listener.accept()
        accepted.close()

    async def test_peer_reset_during_accept_keeps_serving_the_next_peer(self) -> None:
        listener = Mock(wraps=self.listener)
        # Windows translates the fourth argument (WSAECONNRESET), POSIX uses errno.
        listener.accept.side_effect = [
            OSError(errno.ECONNRESET, "peer reset", None, 10054),
            DEFAULT,
        ]

        class Reply(asyncio.Protocol):
            def connection_made(self, transport):
                transport.write(b"1")
                transport.close()

        with (
            patch.object(self.server, "_listener", listener),
            patch.object(self.server, "_protocol", Reply),
        ):
            await self.server.start(backlog=16)
            peer = await self._connect()
            self.assertEqual(await asyncio.wait_for(self.loop.sock_recv(peer, 1), 2), b"1")
            await self._settle()
        self.assertIsNone(self.server.failure)

    async def test_invalid_listener_during_accept_is_fatal(self) -> None:
        listener = Mock(wraps=self.listener)
        failure = OSError(10038, "invalid socket")
        listener.accept.side_effect = failure
        with patch.object(self.server, "_listener", listener):
            await self.server.start(backlog=16)
            await self._connect()
            await asyncio.wait_for(self.server.wait_closed(), 2)
        self.assertIs(self.server.failure, failure)

    async def test_cancelled_handoff_closes_one_owned_socket_without_accept_queue(self) -> None:
        entered = asyncio.Event()
        accepted = []

        async def handoff(_factory, peer):
            accepted.append(peer)
            entered.set()
            await asyncio.Event().wait()

        with patch.object(self.loop, "connect_accepted_socket", handoff):
            await self.server.start(backlog=16)
            await self._connect()
            await asyncio.wait_for(entered.wait(), 2)
            await self._connect()
            await self._connect()
            self.assertEqual(len(accepted), 1)
            self.assertFalse(accepted[0].get_inheritable())
            await self._settle()
        self.assertEqual(accepted[0].fileno(), -1)
        self.assertIsNone(self.server.failure)
        self.assertFalse(any(thread.is_alive() for thread in self.server._pool._threads))

    async def test_failed_handoff_closes_socket_and_reports_failure(self) -> None:
        accepted = []
        failure = ConnectionResetError("injected transport failure")

        async def handoff(_factory, peer):
            accepted.append(peer)
            raise failure

        with patch.object(self.loop, "connect_accepted_socket", handoff):
            await self.server.start(backlog=16)
            await self._connect()
            async with asyncio.timeout(2):
                while self.server.failure is None:
                    await asyncio.sleep(0.001)
        self.assertIs(self.server.failure, failure)
        self.assertEqual(accepted[0].fileno(), -1)

    async def test_native_wait_failure_is_reported_after_startup(self) -> None:
        def wait(timeout):
            if timeout:
                raise OSError("injected native wait failure")
            return False

        with patch.object(self.server, "_wait_readable", wait):
            await self.server.start(backlog=16)
            async with asyncio.timeout(2):
                while self.server.failure is None:
                    await asyncio.sleep(0.001)
        self.assertIsInstance(self.server.failure, OSError)

    async def test_failed_startup_joins_worker_without_closing_callers_listener(self) -> None:
        with (
            patch.object(self.server, "_wait_readable", side_effect=OSError("injected wait")),
            self.assertRaisesRegex(OSError, "injected wait"),
        ):
            await self.server.start(backlog=16)
        self.assertFalse(any(thread.is_alive() for thread in self.server._pool._threads))
        self.assertGreaterEqual(self.listener.fileno(), 0)


if __name__ == "__main__":
    unittest.main()
