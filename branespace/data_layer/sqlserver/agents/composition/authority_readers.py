"""Authority readers joined to the selected conversation session and history."""

from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable


class SessionAuthorityReaders:
    def read_browser_binding(self, binding_id):
        from branespace.data_layer.sqlserver.governance.identity.browser_bindings import (
            _verified_binding_by_column,
        )

        self.require_coherent_read()
        history = self.require_observed_history(self._expected_history)
        if history.history_id != history.identity.history_id:
            raise CoreStorageUnavailable("Restored browser authority is not admitted.")
        return _verified_binding_by_column(
            self._connection, self.transactions, "binding_id", binding_id
        )

    def oauth_resource_reader(self):
        from branespace.data_layer.common.authorization_journal.phase.components import components
        from branespace.data_layer.common.authorization_journal.resource.observation import (
            ResourcePhaseReader,
        )

        return ResourcePhaseReader(self, components(dialect="sqlserver"))

    def oauth_source_reader(self):
        """Bind native sign-in input routines to this session's captured admission."""
        from branespace.data_layer.common.authorization_journal.phase.components import components
        from branespace.data_layer.common.authorization_journal.phase.source_observation import (
            SourcePhaseReader,
        )

        return SourcePhaseReader(self, components(dialect="sqlserver"))

    def oauth_refresh_reader(self):
        """Bind closed native refresh routines to this session's captured admission."""
        from branespace.data_layer.common.authorization_journal.phase.acquisition import (
            RefreshPhaseReader,
        )
        from branespace.data_layer.common.authorization_journal.phase.components import components

        return RefreshPhaseReader(self, components(dialect="sqlserver"))
