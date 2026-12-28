from __future__ import annotations

import unittest

from branespace.app.services.governance.capabilities.invocation_preflights import (
    generic_capability_invocation_unsupported_reason,
)
from branespace.kernel.domain.domain_records.external_authority import (
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_CAPABILITY_NAME,
)
from branespace.kernel.domain.domain_records.plugin_local_authority import (
    DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_CAPABILITY_NAME,
)
from tests.support.capabilities.generic_exclusion_checks import (
    assert_forged_traces_denied,
)
from tests.support.capabilities.generic_exclusions import (
    GenericInvocationFixture,
    four_identity_cases,
)

_CALLER_PLUGIN_ID = "ai.example.domain_records"
_PROVIDER_ID = "ai.example.domain_records.external"
_PROVIDER_PLUGIN_ID = "ai.example.domain_records"
_OTHER_CAPABILITY_NAME = "fixture.echo"
_UNSUPPORTED_REASON = (
    "domain.records.external_authority is not available through generic capability invocation."
)
_PLUGIN_LOCAL_UNSUPPORTED_REASON = (
    "domain.records.plugin_local_authority is not available through generic capability invocation."
)

_INVOCATION = GenericInvocationFixture(
    invocation_id="forged-external-domain-record-invocation",
    caller_plugin_id=_CALLER_PLUGIN_ID,
    provider_id=_PROVIDER_ID,
    provider_plugin_id=_PROVIDER_PLUGIN_ID,
)


class ExternalDomainRecordAuthorityGenericExclusionTests(unittest.TestCase):
    def test_exact_capability_is_excluded_without_reserving_neighboring_names(self) -> None:
        self.assertEqual(
            generic_capability_invocation_unsupported_reason(
                DOMAIN_RECORD_EXTERNAL_AUTHORITY_CAPABILITY_NAME
            ),
            _UNSUPPORTED_REASON,
        )
        for neighboring_name in (
            "domain.records.external_authority.v2",
            "domain.records.external_authorities",
            "domain.records.external_authority.custom",
        ):
            with self.subTest(neighboring_name=neighboring_name):
                self.assertIsNone(
                    generic_capability_invocation_unsupported_reason(neighboring_name)
                )


class PluginLocalDomainRecordAuthorityGenericExclusionTests(unittest.TestCase):
    def test_exact_capability_is_excluded_without_reserving_neighboring_names(self) -> None:
        self.assertEqual(
            generic_capability_invocation_unsupported_reason(
                DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_CAPABILITY_NAME
            ),
            _PLUGIN_LOCAL_UNSUPPORTED_REASON,
        )
        for neighboring_name in (
            "domain.records.plugin_local_authority.v2",
            "domain.records.plugin_local_authorities",
            "domain.records.plugin_local_authority.custom",
        ):
            with self.subTest(neighboring_name=neighboring_name):
                self.assertIsNone(
                    generic_capability_invocation_unsupported_reason(neighboring_name)
                )

    def test_forged_trace_identities_never_touch_database_or_event_sink(self) -> None:
        identity_cases = four_identity_cases(
            DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_CAPABILITY_NAME, _OTHER_CAPABILITY_NAME
        )
        assert_forged_traces_denied(
            self, _INVOCATION, identity_cases, _PLUGIN_LOCAL_UNSUPPORTED_REASON
        )


if __name__ == "__main__":
    unittest.main()
