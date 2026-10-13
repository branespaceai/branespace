"""Oracle authorization history through the existing application store contracts."""

from tests.integration.extensions.authorization.registration_storage.test_ceremony_store import (
    CeremonyStoreContract,
)
from tests.integration.extensions.authorization.registration_storage.test_selection_store import (
    SelectionStoreContract,
)
from tests.integration.extensions.authorization.registration_storage.test_store import (
    RegistrationStoreContract,
)
from tests.integration.substrate.restore.oracle.test_application_contracts import (
    native_fixture_execute,
)
from tests.integration.substrate.restore.oracle.test_relevance_contracts import (
    SelectedOracleFixture,
)


class _OracleAuthorizationFixture(SelectedOracleFixture):
    def setUp(self):
        super().setUp()
        self.provider = self.storage
        self.arrange()

    def reopen(self):
        return self.storage


class OracleRegistrationStoreContractTests(RegistrationStoreContract, _OracleAuthorizationFixture):
    fixture_execute = staticmethod(native_fixture_execute)


class OracleSelectionStoreContractTests(SelectionStoreContract, _OracleAuthorizationFixture):
    fixture_execute = staticmethod(native_fixture_execute)


class OracleCeremonyStoreContractTests(CeremonyStoreContract, _OracleAuthorizationFixture):
    def erase_projection(self, session, relation_id):
        native_fixture_execute(session, "DELETE FROM relations WHERE id = ?", (relation_id,))
