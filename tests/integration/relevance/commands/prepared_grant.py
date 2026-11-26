"""Captured preparation grants never replace fresh dispatch authority."""

from unittest.mock import patch


def assert_prepared_grant_revocation(test):
    test.prepare_index()
    test.authorize_query()
    owner = test.composition.query_service
    prepare = owner._prepare_query_lane
    matching = owner._matching_active_grant
    changed = []

    def grant(scope, *, storage=None):
        test.assertIsNotNone(storage, "Preparation already captured the exact grant")
        return matching(scope, storage=storage)

    def replace_grant(discovered, **values):
        prepared, operation = prepare(discovered, **values)
        test.assertIsNotNone(prepared.facts)
        # An identical grant payload with a new canonical occurrence must not
        # inherit the authority captured before this revoke/regrant sequence.
        ceremony = test.composition.authorization_ceremony
        ceremony._change(discovered.authority_scope, active=False)
        ceremony._change(discovered.authority_scope, active=True)
        changed.append(operation.operation_id)
        return prepared, operation

    with (
        patch.object(owner, "_prepare_query_lane", replace_grant),
        patch.object(
            owner,
            "_matching_active_grant",
            grant,
        ),
    ):
        response = test.query()
    test.assertEqual(response.status_code, 503, response.text)
    test.assertNotIn(test.target, response.text)
    test.assertNotIn("results", response.json())
    test.assertEqual(len(changed), 1)
    states = [event.payload["record"]["state"] for event in test.query_facts()]
    test.assertNotIn("in_flight", states)
    test.assertNotIn("succeeded", states)
