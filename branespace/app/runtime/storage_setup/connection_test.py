"""Transient credentials for the selected adapter's read-only setup probe."""

from branespace.kernel.domain.substrate.secrets import SecretValue

from .credentials import SetupOperationFailure


class ConnectionTestCredentials:
    def __init__(self, home, intent, passwords):
        self._home = home
        self._values = {}
        if type(passwords) is not dict or set(passwords) != {"runtime", "operator"}:
            raise SetupOperationFailure("setup_conflict")
        try:
            for credential in intent.credentials:
                value = passwords[credential.claim.role]
                if (
                    type(value) is not str
                    or not 0 < len(value.encode("utf-8")) <= 4096
                    or "\0" in value
                ):
                    raise ValueError
                self._values[credential.claim.secret_ref] = SecretValue(value)
        except ValueError, UnicodeError:
            self.clear()
            raise SetupOperationFailure("setup_conflict") from None

    def require_home(self, home):
        if self._home != home:
            raise SetupOperationFailure("setup_conflict")

    def read_secret(self, ref):
        # Never fall through to another reference, custody record or native vault.
        if ref not in self._values:
            raise SetupOperationFailure("setup_conflict")
        return self._values[ref]

    def clear(self):
        self._values.clear()
