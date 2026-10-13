"""MySQL authorization history through the existing application store contracts."""

from tests.integration.extensions.authorization.registration_storage.test_ceremony_store import (
    CeremonyStoreContract,
)
from tests.integration.extensions.authorization.registration_storage.test_selection_store import (
    SelectionStoreContract,
)
from tests.integration.extensions.authorization.registration_storage.test_store import (
    RegistrationStoreContract,
)
from tests.integration.substrate.restore.mysql.test_application_contracts import (
    native_fixture_execute,
)
from tests.integration.substrate.restore.mysql.test_relevance_contracts import (
    SelectedMySQLFixture,
)


class _MySQLAuthorizationFixture(SelectedMySQLFixture):
    def setUp(self):
        super().setUp()
        self.provider = self.storage
        self.arrange()

    def reopen(self):
        return self.storage


class MySQLRegistrationStoreContractTests(RegistrationStoreContract, _MySQLAuthorizationFixture):
    fixture_execute = staticmethod(native_fixture_execute)


class MySQLSelectionStoreContractTests(SelectionStoreContract, _MySQLAuthorizationFixture):
    fixture_execute = staticmethod(native_fixture_execute)


class MySQLCeremonyStoreContractTests(CeremonyStoreContract, _MySQLAuthorizationFixture):
    def erase_projection(self, session, relation_id):
        native_fixture_execute(session, "DELETE FROM relations WHERE id = ?", (relation_id,))
