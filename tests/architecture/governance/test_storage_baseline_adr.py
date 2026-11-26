"""The pre-public baseline reset changes no history or effect authority."""

import unittest

from tests.support.architecture.adr_corpus import adr_records


class StorageBaselineDecisionTests(unittest.TestCase):
    def test_prompt_change_proofs_preserve_direct_exit_authority(self):
        records = {number: " ".join(text.split()) for number, _, text in adr_records()}
        for number in ("071", "159", "160", "161", "162", "175"):
            self.assertIn("2026-11-12", records[number])
        self.assertIn("fixed constraints and accounting method during registration", records["071"])
        self.assertIn(
            "guarded native measurement which must confirm the declaration", records["071"]
        )
        for clause in (
            "no local commit touched their complete dependencies",
            "protected database change counter excludes an intervening other-process write",
            "Without that proof it reads again",
            "A time limit alone does not require a reread",
            "fence publication through commit/rollback settlement",
            "No observation survives a human wait or a rolled-back transaction",
            "Stored message content is verified on its first read in a prompt",
            "again in the build making the model request",
            "read fresh the rows directly authorizing it",
            "grant, consent, binding, turn state and cancellation",
            "Native transaction checks",
            "custody/path checks and public plugin edges remain unchanged",
            "Ambiguous allocation provenance prevents retention",
        ):
            self.assertIn(clause, " ".join(records[number] for number in ("175", "159", "071")))
        for clause in (
            "two seconds from read start",
            "Proof consumption",
            "No cached answer grants proof, session or effect authority",
        ):
            self.assertIn(clause, records["162"])
        for number in ("159", "160", "175"):
            self.assertIn("2026-11-16", records[number])

    def test_native_visit_checks_preserve_authority_and_change_boundaries(self):
        from tests.support.architecture.adr_corpus import ADR_DIRECTORY

        records = {number: " ".join(text.split()) for number, _, text in adr_records()}
        for number in ("159", "160", "175"):
            self.assertIn("2026-11-18", records[number])
        for clause in (
            "Old rule: repeated native witnesses and structural audits",
            "visit start and end, after each indivisible adapter-owned write command or fragment",
            "before and after callbacks outside the adapter",
            "No arbitrary callback interleaves a fixed write",
            "An unchanged read segment within a visit contains only fixed adapter-owned reads",
            "other connection access end the segment, not the visit",
            "At most one protected change-counter read serves an unchanged read segment",
            "otherwise fresh counter reads remain required",
            "audited at startup, physical connection open and owned maintenance, not per prompt",
            "invalidate pooled connections and audited profiles, change, reopen and re-audit before ready",
            "schema-current revision detects another Core's maintenance and retires the stale transport",
            "Privileged out-of-band schema, trigger or grant changes require close/restart",
            "Ordinary foreign data writes remain detected",
            "Unexpected or unknown native state invalidates the visit",
            "native rollback-sensitive witnesses, cleanup and direct release authority remain mandatory",
            "At every irreversible exit, read fresh the rows directly authorizing it",
        ):
            self.assertIn(clause, records["175"])
        self.assertIn(
            "2026-11-18 native visit amendment", (ADR_DIRECTORY / "README.md").read_text()
        )

    def test_memory_coordination_is_not_an_independent_database(self):
        from tests.support.architecture.adr_corpus import ADR_DIRECTORY

        records = {number: " ".join(text.split()) for number, _, text in adr_records()}
        self.assertIn("coordination clarification", (ADR_DIRECTORY / "README.md").read_text())
        self.assertIn("file locks instead of SQLite lock databases", records["121"])
        self.assertIn("admits current authority after acquisition", records["121"])
        self.assertIn("not independent SQLite databases", records["175"])
        self.assertIn("Native corpus transactions still own generation predicates", records["175"])

    def test_failure_reporter_construction_uses_history_without_granting_authority(self):
        from tests.support.architecture.adr_corpus import ADR_DIRECTORY

        records = {number: " ".join(text.split()) for number, _, text in adr_records()}
        self.assertIn(
            "reporting-construction clarification", (ADR_DIRECTORY / "README.md").read_text()
        )
        self.assertIn("constructing a reporter grants no effect authority", records["167"])
        self.assertIn("Each later failure write admits that exact history", records["167"])
        self.assertIn("recovery retains its prior-revision capture and comparison", records["175"])

    def test_context_construction_is_local_and_first_effect_selects_current_settings(self):
        from tests.support.architecture.adr_corpus import ADR_DIRECTORY

        records = {number: " ".join(text.split()) for number, _, text in adr_records()}
        self.assertIn(
            "Context-construction clarification", (ADR_DIRECTORY / "README.md").read_text()
        )
        self.assertIn("captured Profile metadata without opening storage", records["095"])
        self.assertIn("first preparation or retention boundary", records["095"])
        self.assertIn(
            "compaction constructors use captured Context Profile metadata", records["175"]
        )

    def test_canonical_commands_share_admission_without_accepting_callback_writes(self):
        from tests.support.architecture.adr_corpus import ADR_DIRECTORY

        records = {number: " ".join(text.split()) for number, _, text in adr_records()}
        self.assertIn("canonical-command clarification", (ADR_DIRECTORY / "README.md").read_text())
        for clause in (
            "materialize caller inputs",
            "existing kernel domain services",
            "arbitrary callback",
        ):
            self.assertIn(clause, records["175"])
        self.assertIn("relation-set clarification", (ADR_DIRECTORY / "README.md").read_text())
        self.assertIn("validates distinct brane endpoints once", records["175"])
        self.assertIn("A failed command cannot leave a partial event/graph set", records["175"])
        self.assertIn("Batched event windows preserve independent bounds", records["175"])
        self.assertIn("a later call observes preceding writes", records["175"])

    def test_memory_fanout_metadata_owns_no_authority_acquisition(self):
        from tests.support.architecture.adr_corpus import ADR_DIRECTORY

        records = {number: " ".join(text.split()) for number, _, text in adr_records()}
        self.assertIn("local custody transitions", records["121"])
        self.assertIn("They grant no effect, corpus or disclosure authority", records["121"])
        self.assertIn("sealed lane collection are local custody operations", records["175"])
        self.assertIn("fanout-metadata clarification", (ADR_DIRECTORY / "README.md").read_text())

    def test_host_handoff_does_not_duplicate_destination_disclosure(self):
        from tests.support.architecture.adr_corpus import ADR_DIRECTORY

        records = {number: " ".join(text.split()) for number, _, text in adr_records()}
        self.assertIn(
            "local session bookkeeping accepts the exact validated terminal Move", records["123"]
        )
        self.assertIn(
            "actual worker frame and subsequent model or remote disclosures", records["159"]
        )
        self.assertIn("Revocation after settlement still blocks disclosure", records["175"])
        companion = (
            ADR_DIRECTORY
            / "companions"
            / "2026-07-26-dynamic-sequential-agent-run-and-computer-delegation-contract.md"
        ).read_text()
        self.assertIn("2026-11-04 host-handoff clarification", companion)
        self.assertIn("host-handoff clarification", (ADR_DIRECTORY / "README.md").read_text())

    def test_recall_claim_owns_revision_and_acknowledged_intent(self):
        from tests.support.architecture.adr_corpus import ADR_DIRECTORY

        records = {number: " ".join(text.split()) for number, _, text in adr_records()}
        self.assertIn("cannot be acknowledged from a provisional writer", records["123"])
        self.assertIn("dispatch does not reread that immutable fact", records["121"])
        self.assertIn("without a separate runtime observation", records["175"])
        self.assertIn(
            "Later effects and destination disclosures retain fresh admission", records["175"]
        )
        companion = (
            ADR_DIRECTORY
            / "companions"
            / "2026-07-26-dynamic-sequential-agent-run-and-computer-delegation-contract.md"
        ).read_text()
        self.assertIn("2026-11-04 Recall ownership clarification", companion)
        self.assertIn("Recall ownership clarification", (ADR_DIRECTORY / "README.md").read_text())

    def test_worker_initialization_owns_facts_after_resource_preparation(self):
        from tests.support.architecture.adr_corpus import ADR_DIRECTORY

        records = {number: " ".join(text.split()) for number, _, text in adr_records()}
        self.assertIn(
            "Inert Run/model owner constructors validate captured identity", records["123"]
        )
        self.assertIn("initialization does not invoke the Computer resolver again", records["175"])
        for number in ("123", "175"):
            self.assertIn("without independent Profile or turn reads", records[number])
        self.assertIn("constructing the transfer opens no independent observation", records["121"])
        companion = (
            ADR_DIRECTORY
            / "companions"
            / "2026-07-26-dynamic-sequential-agent-run-and-computer-delegation-contract.md"
        ).read_text()
        self.assertIn("2026-11-04 worker-initialization clarification", companion)
        self.assertIn(
            "worker-initialization clarification", (ADR_DIRECTORY / "README.md").read_text()
        )

    def test_admitted_read_snapshot_and_explicit_completion_are_distinct(self):
        from tests.support.architecture.adr_corpus import ADR_DIRECTORY

        records = {number: " ".join(text.split()) for number, _, text in adr_records()}
        self.assertIn("Its observation point is that snapshot, not release time", records["175"])
        self.assertIn("without a second admission-header acquisition", records["175"])
        self.assertIn(
            "Explicit committed-prefix completion or a supplied independent confirmation",
            records["175"],
        )
        self.assertIn("admitted-read clarification", (ADR_DIRECTORY / "README.md").read_text())

    def test_memory_corpus_writer_owns_participant_authority_after_waiting(self):
        from tests.support.architecture.adr_corpus import ADR_DIRECTORY

        records = {number: " ".join(text.split()) for number, _, text in adr_records()}
        self.assertIn("selected writer owns participant authority", records["121"])
        self.assertIn("outer caller's custody check remains separate", records["121"])
        self.assertIn(
            "exact committed Memory intents support inert handle construction", records["175"]
        )
        self.assertIn(
            "Provider disclosure, Recall release and independent intent owners retain",
            records["175"],
        )
        self.assertIn("Memory-callback clarification", (ADR_DIRECTORY / "README.md").read_text())

    def test_preparation_return_is_data_and_steering_belongs_to_model_claim(self):
        from tests.support.architecture.adr_corpus import ADR_DIRECTORY

        records = {number: " ".join(text.split()) for number, _, text in adr_records()}
        self.assertIn("native measurement result validation is local", records["071"])
        self.assertIn("internal value acceptance does not authorize a later effect", records["095"])
        self.assertIn("model claim also owns the local steering-queue observation", records["123"])
        self.assertIn("selected transaction's existing private-input port", records["175"])
        companion = (
            ADR_DIRECTORY
            / "companions"
            / "2026-07-26-dynamic-sequential-agent-run-and-computer-delegation-contract.md"
        ).read_text()
        self.assertIn("2026-11-04 preparation clarification", companion)
        self.assertIn("preparation-result amendment", (ADR_DIRECTORY / "README.md").read_text())

    def test_cancel_reservation_does_not_replace_durable_terminal_authority(self):
        from tests.support.architecture.adr_corpus import ADR_DIRECTORY

        records = {number: " ".join(text.split()) for number, _, text in adr_records()}
        self.assertIn(
            "a local cancellation reservation does not suppress normal terminalization",
            records["123"],
        )
        self.assertIn("classification or bounded publication wait", records["123"])
        companion = (
            ADR_DIRECTORY
            / "companions"
            / "2026-07-26-dynamic-sequential-agent-run-and-computer-delegation-contract.md"
        ).read_text()
        self.assertIn("External attempts remain closed", companion)
        self.assertIn(
            "cancellation-completion clarification", (ADR_DIRECTORY / "README.md").read_text()
        )

    def test_known_authority_failure_is_not_erased_by_reapproval(self):
        from tests.support.architecture.adr_corpus import ADR_DIRECTORY

        records = {number: " ".join(text.split()) for number, _, text in adr_records()}
        self.assertIn("Later reapproval cannot erase that fatal attempt", records["123"])
        companion = (
            ADR_DIRECTORY
            / "companions"
            / "2026-07-26-dynamic-sequential-agent-run-and-computer-delegation-contract.md"
        ).read_text()
        self.assertIn("unavailable authority evidence still forbids closure", companion)
        self.assertIn("known-denial clarification", (ADR_DIRECTORY / "README.md").read_text())

    def test_native_request_consumption_retains_current_authority(self):
        from tests.support.architecture.adr_corpus import ADR_DIRECTORY

        records = {number: " ".join(text.split()) for number, _, text in adr_records()}
        self.assertIn(
            "request consumption again requires current model/Context authority", records["071"]
        )
        self.assertIn(
            "Prepared-request consumption also requires current authority", records["095"]
        )
        self.assertIn("native-handoff correction", (ADR_DIRECTORY / "README.md").read_text())
        for number in ("071", "095"):
            self.assertIn("without repeating Computer resolution", records[number])
        self.assertIn("release-ownership clarification", (ADR_DIRECTORY / "README.md").read_text())

    def test_model_settlement_owns_context_use_and_provisional_receipt(self):
        from tests.support.architecture.adr_corpus import ADR_DIRECTORY

        records = {number: " ".join(text.split()) for number, _, text in adr_records()}
        self.assertIn(
            "model settlement owns its terminal facts, Context-generation use", records["123"]
        )
        self.assertIn("revocation or cancellation cannot erase its provenance", records["095"])
        self.assertIn("Native guards protect pure receipt validation", records["175"])
        companion = (
            ADR_DIRECTORY
            / "companions"
            / "2026-07-26-dynamic-sequential-agent-run-and-computer-delegation-contract.md"
        ).read_text()
        self.assertIn("2026-11-04 settlement amendment", companion)
        self.assertIn("model-settlement amendment", (ADR_DIRECTORY / "README.md").read_text())

    def test_embedding_claim_and_settlement_keep_provider_and_authority_boundaries(self):
        records = {number: " ".join(text.split()) for number, _, text in adr_records()}
        self.assertIn("Sealed metadata is never a retained permission verdict", records["121"])
        self.assertIn("no provider call spans either transaction", records["175"])
        self.assertIn(
            "Subsequent credential/effect callbacks still acquire their own current authority",
            records["175"],
        )
        self.assertIn(
            "Unknown commit or cleanup never grants dispatch, release or replay", records["175"]
        )

    def test_aggregate_terminal_writer_owns_cancellation_revision_and_receipt(self):
        from tests.support.architecture.adr_corpus import ADR_DIRECTORY

        records = {number: " ".join(text.split()) for number, _, text in adr_records()}
        self.assertIn(
            "Aggregate Run completion applies the same writer-owned receipt rule", records["123"]
        )
        self.assertIn(
            "Explicit cancellation callers still supply their exact reserved revision",
            records["123"],
        )
        self.assertIn("Frozen local records cannot repair lost acknowledgements", records["123"])
        self.assertIn("without a second scan", records["123"])
        self.assertIn("Receipt validation shares that detached evidence", records["175"])
        self.assertIn("Requested cancellation causes rollback and transfer", records["175"])
        companion = (
            ADR_DIRECTORY
            / "companions"
            / "2026-07-26-dynamic-sequential-agent-run-and-computer-delegation-contract.md"
        ).read_text()
        self.assertIn("aggregate-terminal amendment", companion)
        self.assertIn("repeat a consumed validation", companion)
        self.assertIn("aggregate-prefix clarification", (ADR_DIRECTORY / "README.md").read_text())
        self.assertIn("aggregate-terminal amendment", (ADR_DIRECTORY / "README.md").read_text())

    def test_delivery_owns_facts_without_repeating_effect_preparation(self):
        from tests.support.architecture.adr_corpus import ADR_DIRECTORY

        records = {number: " ".join(text.split()) for number, _, text in adr_records()}
        self.assertIn("including the complete bounded Move prefix", records["123"])
        self.assertIn(
            "local cancellation lock spans the final decision and bounded enqueue", records["123"]
        )
        self.assertIn("does not borrow model-admission policy", records["175"])
        companion = (
            ADR_DIRECTORY
            / "companions"
            / "2026-07-26-dynamic-sequential-agent-run-and-computer-delegation-contract.md"
        ).read_text()
        self.assertIn("post-resolver authority", companion)
        self.assertIn("delivery clarification", (ADR_DIRECTORY / "README.md").read_text())

    def test_observe_claim_and_settlement_own_memory_facts_atomically(self):
        records = {number: " ".join(text.split()) for number, _, text in adr_records()}
        self.assertIn("one claim transaction also appends the exact Memory intent", records["175"])
        self.assertIn("observation terminal atomically", records["123"])
        self.assertIn("Standalone callers retain their own writers", records["121"])

    def test_observe_claim_custody_does_not_replace_memory_authority(self):
        records = {number: " ".join(text.split()) for number, _, text in adr_records()}
        self.assertIn("repeated claim-affinity checks perform no database work", records["123"])
        self.assertIn("a claim is not permission", records["123"])
        self.assertIn("Only the live issuing ledger can settle it", records["175"])
        self.assertIn("actual Memory effect/corpus operations still admit", records["175"])

    def test_observation_writers_own_receipts_without_granting_later_authority(self):
        from tests.support.architecture.adr_corpus import ADR_DIRECTORY

        records = {number: " ".join(text.split()) for number, _, text in adr_records()}
        self.assertIn("Observe claim and terminal receipts are validated inside", records["123"])
        self.assertIn("aggregate Run receipts, current effect authority", records["123"])
        self.assertIn(
            "Observe claim/terminal writers follow the same acknowledgement rule", records["175"]
        )
        companion = (
            ADR_DIRECTORY
            / "companions"
            / "2026-07-26-dynamic-sequential-agent-run-and-computer-delegation-contract.md"
        ).read_text()
        self.assertIn("2026-11-03 Observe-receipt amendment", companion)
        self.assertIn("Observe-receipt amendment", (ADR_DIRECTORY / "README.md").read_text())

    def test_context_checks_and_retention_misses_have_one_observation_owner(self):
        records = {number: " ".join(text.split()) for number, _, text in adr_records()}
        self.assertIn("Context preparation validates current Run/delegation", records["095"])
        self.assertIn("does not re-resolve a Computer resource", records["095"])
        self.assertIn(
            "Computer resource resolution belongs to actual role admission", records["123"]
        )
        self.assertIn("a cache miss does not open a second visibility cut", records["175"])

    def test_inert_plugin_database_handles_do_not_acquire_authority(self):
        records = {number: " ".join(text.split()) for number, _, text in adr_records()}
        self.assertIn(
            "creating or checking a handle grants no data access and opens no storage",
            records["175"],
        )
        self.assertIn("each actual callback acquires fresh authority after waiting", records["121"])

    def test_owned_metadata_observations_preserve_transaction_and_plugin_boundaries(self):
        records = {number: " ".join(text.split()) for number, _, text in adr_records()}
        for clause in (
            "Host metadata validation inside an existing owned transaction",
            "cannot advance retained publication frontiers before successful owner settlement",
            "plugin callbacks do not inherit this access",
        ):
            self.assertIn(clause, records["175"])
        self.assertIn("Generation retention bounds are not Profile validity limits", records["159"])
        self.assertIn("without provider callbacks inside a storage phase", records["159"])

    def test_content_sealing_has_no_database_authority_boundary(self):
        from tests.support.architecture.adr_corpus import ADR_DIRECTORY

        records = {number: " ".join(text.split()) for number, _, text in adr_records()}
        self.assertIn("no storage acquisition or grant of effect authority", records["123"])
        companion = (
            ADR_DIRECTORY
            / "companions"
            / "2026-07-26-dynamic-sequential-agent-run-and-computer-delegation-contract.md"
        ).read_text()
        self.assertIn("excluded from Section 9's durable role-callback checks", companion)

    def test_canonical_event_command_acknowledgement_is_distinct_from_cleanup(self):
        records = {number: " ".join(text.split()) for number, _, text in adr_records()}
        for clause in (
            "without a second snapshot to reread them",
            "Lost commit acknowledgement remains unknown",
            "known commit with unconfirmed cleanup remains committed",
            "ADR-123 retains exact aggregate receipt validation",
        ):
            self.assertIn(clause, records["175"])
        self.assertIn(
            "Receipt validators cannot mutate storage, including through rolled-back savepoints",
            records["123"],
        )
        self.assertIn(
            "custody acknowledgement follows commit and confirmed cleanup", records["123"]
        )
        self.assertIn("Direct-supervised execution is unchanged", records["122"])

    def test_atomic_model_start_requires_acknowledged_commit_and_cleanup(self):
        from tests.support.architecture.adr_corpus import ADR_DIRECTORY

        records = {number: " ".join(text.split()) for number, _, text in adr_records()}
        self.assertIn("unknown commit or failed cleanup forbids dispatch and retry", records["123"])
        self.assertIn("canonical-event, model-start and shared Move T1/T2 owners", records["175"])
        companion = (
            ADR_DIRECTORY
            / "companions"
            / "2026-07-26-dynamic-sequential-agent-run-and-computer-delegation-contract.md"
        ).read_text()
        self.assertIn("Terminal provenance remains a later operation", companion)
        self.assertIn("2026-11-03 model-start amendment", (ADR_DIRECTORY / "README.md").read_text())

    def test_baseline_cutover_is_bounded_by_the_accepted_storage_decisions(self):
        records = {number: " ".join(text.split()) for number, _, text in adr_records()}
        for number, clauses in {
            "001": (
                "one-time pre-release baseline",
                "without replaying retired intermediate schemas",
                "neither initialization nor maintenance may rewrite",
                "baseline resources are immutable",
            ),
            "175": (
                "This one-time cutover admits fresh stores only",
                "does not rewrite applied receipts",
                "transactional or nontransactional DDL recovery retain their engine-owned rules",
            ),
        }.items():
            for clause in clauses:
                with self.subTest(adr=number, clause=clause):
                    self.assertIn(clause, records[number])
