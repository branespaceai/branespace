from __future__ import annotations

import socket
import sys
import time
import unittest

from branespace.app.runtime.computer_windows.custody import WindowsChildCustody
from branespace.app.runtime.computer_windows.native import create_worker


@unittest.skipUnless(sys.platform == "win32", "requires native Windows handles")
class WindowsProcessTests(unittest.TestCase):
    def test_inherited_sockets_and_exact_exit(self):
        parent, child = socket.socketpair()
        live_parent, live_child = socket.socketpair()
        custody = WindowsChildCustody()
        try:
            code = (
                "import socket,sys; "
                "a=socket.socket(fileno=int(sys.argv[1])); "
                "b=socket.socket(fileno=int(sys.argv[2])); "
                "a.sendall(b'ready'); "
                "x=b.recv(1); a.sendall(x); "
                "a.shutdown(socket.SHUT_WR); a.close(); b.close(); sys.exit(23)"
            )
            receipt = create_worker(
                (
                    sys.executable,
                    "-I",
                    "-B",
                    "-c",
                    code,
                    str(child.fileno()),
                    str(live_child.fileno()),
                ),
                inherited_sockets=(child.fileno(), live_child.fileno()),
                before_create=lambda: None,
            )
            custody.adopt(receipt)
            child.close()
            live_child.close()
            parent.settimeout(3)
            self.assertEqual(parent.recv(5), b"ready")
            self.assertEqual(custody.observe()[0], "OWNED_RUNNING")
            live_parent.sendall(b"C")
            self.assertEqual(parent.recv(1), b"C")
            self.assertEqual(parent.recv(1), b"")
            deadline = time.monotonic() + 2
            while custody.observe()[0] == "OWNED_RUNNING" and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertEqual(custody.snapshot(), ("EXACT_EXITED", 23))
            self.assertIsNone(receipt.info.process)
            self.assertIsNone(receipt.job)
        finally:
            parent.close()
            child.close()
            live_parent.close()
            live_child.close()
            custody.terminate()


if __name__ == "__main__":
    unittest.main()
