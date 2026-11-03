"""SQLServer authorization history through the existing application store contracts."""

from tests.integration.extensions.authorization.lifecycle.test_selected_refresh import (
    SelectedRefreshContract,
)
from tests.integration.extensions.authorization.registration_storage.test_ceremony_store import (
    CeremonyStoreContract,
)
from tests.integration.extensions.authorization.registration_storage.test_disconnect import (
    DisconnectContract,
)
from tests.integration.extensions.authorization.registration_storage.test_discovery_writer import (
    DiscoveryWriterContract,
)
from tests.integration.extensions.authorization.registration_storage.test_selection_store import (
    SelectionStoreContract,
)
from tests.integration.extensions.authorization.registration_storage.test_store import (
    RegistrationStoreContract,
)
from tests.integration.extensions.authorization.registration_storage.typed_selection_fixture import (
    TypedSelectionFixture,
)
from tests.integration.substrate.restore.sqlserver.fixture import (
    native_fixture_execute,
)
from tests.integration.substrate.restore.sqlserver.test_relevance_contracts import (
    SelectedSQLServerFixture,
)


class _SQLServerAuthorizationFixture(SelectedSQLServerFixture):
    def setUp(self):
        from branespace.bootstrap.home.paths import ensure_home

        super().setUp()
        ensure_home(self.home)
        self.provider = self.storage
        self.arrange()

    def reopen(self):
        return self.storage


class SQLServerRegistrationStoreContractTests(
    RegistrationStoreContract, _SQLServerAuthorizationFixture
):
    fixture_execute = staticmethod(native_fixture_execute)


class SQLServerSelectionStoreContractTests(SelectionStoreContract, _SQLServerAuthorizationFixture):
    fixture_execute = staticmethod(native_fixture_execute)


class SQLServerCeremonyStoreContractTests(CeremonyStoreContract, _SQLServerAuthorizationFixture):
    def erase_projection(self, session, relation_id):
        native_fixture_execute(session, "DELETE FROM relations WHERE id = ?", (relation_id,))


# Run the same mounted consent, callback, publication and ambiguous-outcome
# scenarios as SQLite/PostgreSQL against each explicitly provisioned fixture.
class SQLServerDiscoveryWriterTests(DiscoveryWriterContract, _SQLServerAuthorizationFixture):
    pass


class SQLServerTypedDiscoveryWriterTests(
    DiscoveryWriterContract, TypedSelectionFixture, _SQLServerAuthorizationFixture
):
    arrange = TypedSelectionFixture.arrange
    consumer_class = "typed_capability"


class SQLServerSelectedRefreshTests(SelectedRefreshContract, _SQLServerAuthorizationFixture):
    pass


class SQLServerDisconnectTests(DisconnectContract, _SQLServerAuthorizationFixture):
    pass
