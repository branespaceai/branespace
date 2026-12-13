from __future__ import annotations

from .profile_scoped_caller_evidence_support import (
    _AGENT_PLUGIN_ID,
    _AGENT_PROVIDER_ID,
    PROFILE_SCOPED_CALLER_SOURCE_PATHS,
    AgentRunMemoryAwareAuthorityScope,
    AgentRunMemoryAwareBinding,
    PreparedMemoryRecallPlan,
    _admit_recall,
    _finalize_memory_recall_profile_caller,
    _MemoryProfileScopedCallerUnavailable,
    ast,
    copy,
    json,
    pickle,
    replace,
)


class MemoryProfileScopedCallerEvidenceSealCases:
    def test_final_and_participant_seals_reject_replacements_and_revocation(self) -> None:
        fixture = self.fixture
        seal = _finalize_memory_recall_profile_caller(
            claim=_admit_recall(fixture)[0],
            binding=fixture.binding,
            authority_scope=fixture.authority_scope,
            plan=fixture.recall_plan,
        )
        participant_seals = seal._ordered_participant_seals()
        equivalent_binding = AgentRunMemoryAwareBinding.from_payload(fixture.binding.payload)
        equivalent_authority = AgentRunMemoryAwareAuthorityScope.from_payload(
            fixture.authority_scope.payload
        )
        equivalent_plan = PreparedMemoryRecallPlan(
            caller_activation=fixture.agent_activation,
            participants=fixture.recall_plan.participants,
        )
        for binding, authority, plan in (
            (equivalent_binding, fixture.authority_scope, fixture.recall_plan),
            (fixture.binding, equivalent_authority, fixture.recall_plan),
            (fixture.binding, fixture.authority_scope, equivalent_plan),
        ):
            with self.assertRaises(_MemoryProfileScopedCallerUnavailable):
                seal._revalidate_caller_and_seal_structure(
                    binding=binding,
                    authority_scope=authority,
                    plan=plan,
                )

        first = participant_seals[0]
        equivalent_participant = replace(fixture.recall_plan.participants[0])
        with self.assertRaises(_MemoryProfileScopedCallerUnavailable):
            first._revalidate_owner_and_participant_structure(
                caller_seal=seal,
                participant=equivalent_participant,
            )
        first._revoke()
        with self.assertRaises(_MemoryProfileScopedCallerUnavailable):
            first._revalidate_owner_and_participant_structure(
                caller_seal=seal,
                participant=fixture.recall_plan.participants[0],
            )
        participant_seals[1]._revalidate_owner_and_participant_structure(
            caller_seal=seal,
            participant=fixture.recall_plan.participants[1],
        )
        seal._revoke()
        with self.assertRaises(_MemoryProfileScopedCallerUnavailable):
            participant_seals[1]._revalidate_owner_and_participant_structure(
                caller_seal=seal,
                participant=fixture.recall_plan.participants[1],
            )

        claim = _admit_recall(fixture)[0]
        claim_owned_seal = _finalize_memory_recall_profile_caller(
            claim=claim,
            binding=fixture.binding,
            authority_scope=fixture.authority_scope,
            plan=fixture.recall_plan,
        )
        claim_owned_participant = claim_owned_seal._ordered_participant_seals()[0]
        claim._revoke()
        with self.assertRaises(_MemoryProfileScopedCallerUnavailable):
            claim_owned_seal._revalidate_caller_and_seal_structure(
                binding=fixture.binding,
                authority_scope=fixture.authority_scope,
                plan=fixture.recall_plan,
            )
        with self.assertRaises(_MemoryProfileScopedCallerUnavailable):
            claim_owned_participant._revalidate_owner_and_participant_structure(
                caller_seal=claim_owned_seal,
                participant=fixture.recall_plan.participants[0],
            )

    def test_claims_and_seals_are_repr_hidden_noncopyable_and_nonserializable(self) -> None:
        fixture = self.fixture
        claim, lease = _admit_recall(fixture)
        seal = _finalize_memory_recall_profile_caller(
            claim=claim,
            binding=fixture.binding,
            authority_scope=fixture.authority_scope,
            plan=fixture.recall_plan,
        )
        participant = seal._ordered_participant_seals()[0]
        for value in (claim, lease, seal, participant):
            rendered = repr(value)
            self.assertNotIn(_AGENT_PROVIDER_ID, rendered)
            self.assertNotIn(_AGENT_PLUGIN_ID, rendered)
            self.assertNotIn("sha256:", rendered)
            self.assertNotIn("0x", rendered)
            self.assertFalse(hasattr(value, "__dict__"))
            with self.assertRaises(TypeError):
                copy.copy(value)
            with self.assertRaises(TypeError):
                copy.deepcopy(value)
            with self.assertRaises(TypeError):
                pickle.dumps(value)
            with self.assertRaises(TypeError):
                json.dumps(value)

    def test_module_boundary_is_private_exact_typed_and_effect_free(self) -> None:
        trees_by_name = {
            path.name: ast.parse(path.read_text(encoding="utf-8"))
            for path in PROFILE_SCOPED_CALLER_SOURCE_PATHS
        }
        self.assertEqual(
            tuple(trees_by_name),
            (
                "caller_evidence.py",
                "caller_operations.py",
                "caller_owners.py",
            ),
        )
        for source_name, tree in trees_by_name.items():
            with self.subTest(source_name=source_name, boundary="private"):
                all_assignments = tuple(
                    node
                    for node in tree.body
                    if isinstance(node, ast.AnnAssign)
                    and isinstance(node.target, ast.Name)
                    and node.target.id == "__all__"
                )
                self.assertEqual(len(all_assignments), 1)
                self.assertEqual(ast.literal_eval(all_assignments[0].value), ())
                self.assertEqual(
                    tuple(
                        node.name
                        for node in tree.body
                        if isinstance(
                            node,
                            ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef,
                        )
                        and not node.name.startswith("_")
                    ),
                    (),
                )

        type_checking_blocks_by_name = {
            source_name: tuple(
                node
                for node in tree.body
                if isinstance(node, ast.If)
                and isinstance(node.test, ast.Name)
                and node.test.id == "TYPE_CHECKING"
            )
            for source_name, tree in trees_by_name.items()
        }
        self.assertEqual(
            {name: len(blocks) for name, blocks in type_checking_blocks_by_name.items()},
            {
                "caller_evidence.py": 1,
                "caller_operations.py": 1,
                "caller_owners.py": 1,
            },
        )
        activation_type_imports_by_name = {
            source_name: tuple(
                node
                for block in blocks
                for node in block.body
                if isinstance(node, ast.ImportFrom)
                and node.module == "branespace.app.services.extensions.runtime"
            )
            for source_name, blocks in type_checking_blocks_by_name.items()
        }
        self.assertEqual(
            {
                source_name: tuple(
                    tuple((alias.name, alias.asname) for alias in node.names) for node in imports
                )
                for source_name, imports in activation_type_imports_by_name.items()
            },
            {
                "caller_evidence.py": ((("ActivatedPluginManifestDigest", None),),),
                "caller_operations.py": (),
                "caller_owners.py": (
                    (
                        ("ActivatedPluginManifestDigest", None),
                        ("MountedPluginRuntime", None),
                    ),
                ),
            },
        )
        allowed_activation_type_imports = {
            node for imports in activation_type_imports_by_name.values() for node in imports
        }
        allowed_runtime_observation_imports = {
            node
            for node in trees_by_name["caller_evidence.py"].body
            if isinstance(node, ast.ImportFrom)
            and node.module == "branespace.app.services.extensions.runtime.mounted.observations"
            and tuple((alias.name, alias.asname) for alias in node.names)
            == (("observe_runtime_publications", None),)
        }
        self.assertEqual(len(allowed_runtime_observation_imports), 1)

        functions = {
            node.name: (source_name, node)
            for source_name, tree in trees_by_name.items()
            for node in tree.body
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
        }
        expected_entrypoints = {
            "_begin_memory_recall_profile_caller_construction": (
                "caller_operations.py",
                (
                    (
                        "outer_prebinding",
                        "_AgentRunMemoryAwareOuterPrebinding",
                    ),
                    (
                        "selections",
                        "tuple[_MemoryRecallPrebindingSelection, ...]",
                    ),
                ),
                "_MemoryRecallProfileCallerConstructionClaim",
            ),
            "_begin_memory_observe_profile_caller_construction": (
                "caller_operations.py",
                (
                    (
                        "outer_prebinding",
                        "_AgentRunMemoryAwareOuterPrebinding",
                    ),
                    (
                        "selections",
                        "tuple[_MemoryObservePrebindingSelection, ...]",
                    ),
                ),
                "_MemoryObserveProfileCallerConstructionClaim",
            ),
            "_finalize_memory_profile_scoped_callers": (
                "caller_operations.py",
                (
                    (
                        "recall_claim",
                        "_MemoryRecallProfileCallerConstructionClaim",
                    ),
                    (
                        "observe_claim",
                        "_MemoryObserveProfileCallerConstructionClaim",
                    ),
                    ("binding", "AgentRunMemoryAwareBinding"),
                    ("authority_scope", "AgentRunMemoryAwareAuthorityScope"),
                    ("recall_plan", "PreparedMemoryRecallPlan"),
                    ("observe_plan", "PreparedMemoryObservePlan"),
                ),
                "tuple[_FinalizedMemoryRecallCallerSeal, _FinalizedMemoryObserveCallerSeal]",
            ),
        }
        for function_name, (
            expected_owner,
            expected_parameters,
            expected_return,
        ) in expected_entrypoints.items():
            with self.subTest(function_name=function_name):
                owner, function = functions[function_name]
                self.assertEqual(owner, expected_owner)
                self.assertIs(type(function), ast.FunctionDef)
                self.assertEqual(function.args.posonlyargs, [])
                self.assertEqual(function.args.args, [])
                self.assertIsNone(function.args.vararg)
                self.assertIsNone(function.args.kwarg)
                self.assertEqual(
                    tuple(
                        (argument.arg, ast.unparse(argument.annotation))
                        for argument in function.args.kwonlyargs
                    ),
                    expected_parameters,
                )
                self.assertEqual(function.args.kw_defaults, [None] * len(expected_parameters))
                self.assertIsNotNone(function.returns)
                assert function.returns is not None
                self.assertEqual(ast.unparse(function.returns), expected_return)

        classes = {
            node.name: (source_name, node)
            for source_name, tree in trees_by_name.items()
            for node in tree.body
            if isinstance(node, ast.ClassDef)
        }
        expected_methods = {
            ("_MemoryRecallProfileCallerConstructionClaim", "_begin_plan_admission"): (
                "caller_owners.py",
                (
                    ("selections", "tuple[_MemoryRecallPrebindingSelection, ...]"),
                    ("runtime_observation", None),
                ),
                (None, "None"),
                "_MemoryRecallProfilePlanAdmissionLease",
            ),
            ("_MemoryObserveProfileCallerConstructionClaim", "_begin_plan_admission"): (
                "caller_owners.py",
                (
                    ("selections", "tuple[_MemoryObservePrebindingSelection, ...]"),
                    ("runtime_observation", None),
                ),
                (None, "None"),
                "_MemoryObserveProfilePlanAdmissionLease",
            ),
            ("_ProfilePlanAdmissionLease", "_bind_caller_activation"): (
                "caller_owners.py",
                (("caller_activation", "ActivatedPluginManifestDigest"),),
                (None,),
                "None",
            ),
            ("_ProfilePlanAdmissionLease", "_bind_exact_mounted_runtime"): (
                "caller_owners.py",
                (
                    ("mounted_runtime", "MountedPluginRuntime"),
                    ("app_home", "Path"),
                    ("source_roots", "tuple[Path, ...]"),
                    ("runtime_observation", None),
                ),
                (None, None, None, "None"),
                "ActivatedPluginManifestDigest",
            ),
            ("_ProfilePlanAdmissionLease", "_revalidate_bound_caller_activation"): (
                "caller_owners.py",
                (("caller_activation", "ActivatedPluginManifestDigest"),),
                (None,),
                "None",
            ),
            ("_ProfilePlanAdmissionLease", "_revalidate_exact_mounted_runtime"): (
                "caller_owners.py",
                (
                    ("mounted_runtime", "MountedPluginRuntime"),
                    ("app_home", "Path"),
                    ("source_roots", "tuple[Path, ...]"),
                    ("runtime_observation", None),
                ),
                (None, None, None, "None"),
                "ActivatedPluginManifestDigest",
            ),
            ("_ProfilePlanAdmissionLease", "_revalidate_exact_selections"): (
                "caller_owners.py",
                (
                    (
                        "selections",
                        "tuple[_MemoryRecallPrebindingSelection, ...] | "
                        "tuple[_MemoryObservePrebindingSelection, ...]",
                    ),
                    ("runtime_observation", None),
                ),
                (None, "None"),
                "None",
            ),
            ("_ProfilePlanAdmissionLease", "_revoke"): (
                "caller_owners.py",
                (),
                (),
                "None",
            ),
            ("_MemoryRecallProfilePlanAdmissionLease", "_claim_selection_once"): (
                "caller_owners.py",
                (
                    ("selection", "_MemoryRecallPrebindingSelection"),
                    ("runtime_observation", None),
                ),
                (None, "None"),
                "_MemoryRecallPrebindingSelection",
            ),
            ("_MemoryRecallProfilePlanAdmissionLease", "_complete"): (
                "caller_owners.py",
                (
                    ("plan", "PreparedMemoryRecallPlan"),
                    ("runtime_observation", None),
                ),
                (None, "None"),
                "None",
            ),
            ("_MemoryObserveProfilePlanAdmissionLease", "_claim_selection_once"): (
                "caller_owners.py",
                (
                    ("selection", "_MemoryObservePrebindingSelection"),
                    ("runtime_observation", None),
                ),
                (None, "None"),
                "_MemoryObservePrebindingSelection",
            ),
            ("_MemoryObserveProfilePlanAdmissionLease", "_complete"): (
                "caller_owners.py",
                (
                    ("plan", "PreparedMemoryObservePlan"),
                    ("runtime_observation", None),
                ),
                (None, "None"),
                "None",
            ),
        }
        for (class_name, method_name), (
            expected_owner,
            expected_parameters,
            expected_defaults,
            expected_return,
        ) in expected_methods.items():
            with self.subTest(class_name=class_name, method_name=method_name):
                owner, class_definition = classes[class_name]
                self.assertEqual(owner, expected_owner)
                method = next(
                    node
                    for node in class_definition.body
                    if isinstance(node, ast.FunctionDef) and node.name == method_name
                )
                self.assertEqual(
                    tuple(argument.arg for argument in method.args.args),
                    ("self",),
                )
                self.assertIsNone(method.args.vararg)
                self.assertIsNone(method.args.kwarg)
                self.assertEqual(
                    tuple(
                        (
                            argument.arg,
                            None
                            if argument.annotation is None
                            else ast.unparse(argument.annotation),
                        )
                        for argument in method.args.kwonlyargs
                    ),
                    expected_parameters,
                )
                self.assertEqual(
                    tuple(
                        None if default is None else ast.unparse(default)
                        for default in method.args.kw_defaults
                    ),
                    expected_defaults,
                )
                self.assertIsNotNone(method.returns)
                assert method.returns is not None
                self.assertEqual(ast.unparse(method.returns), expected_return)

        forbidden_import_prefixes = (
            "sqlite3",
            "branespace.data_layer",
            "branespace.app.services.extensions.runtime",
            "branespace.app.services.memory.provider_databases",
            "branespace.app.services.memory.operation_databases.database_facets",
            "branespace.kernel.services.secrets",
        )
        forbidden_identifier_fragments = (
            "callback",
            "content",
            "database",
            "handler",
            "host_identity",
            "mounted_runtime",
            "prompt",
            "request",
            "text_inputs",
        )
        forbidden_calls = {
            "append_event",
            "commit",
            "connect",
            "execute",
            "executemany",
            "grant",
            "handler",
            "invoke_capability_provider",
            "invoke_prepared_capability_provider",
            "invoke_provider_handler",
            "open",
            "resolve_secret",
            "rollback",
        }
        exact_mounted_runtime_method_locations = {
            ("caller_owners.py", line)
            for method_name in (
                "_bind_exact_mounted_runtime",
                "_revalidate_exact_mounted_runtime",
            )
            for method in classes["_ProfilePlanAdmissionLease"][1].body
            if isinstance(method, ast.FunctionDef) and method.name == method_name
            for line in range(method.lineno, (method.end_lineno or method.lineno) + 1)
        }
        offenders: list[str] = []
        for source_name, tree in trees_by_name.items():
            for node in ast.walk(tree):
                imported_names: tuple[str, ...] = ()
                if isinstance(node, ast.Import):
                    imported_names = tuple(alias.name for alias in node.names)
                elif isinstance(node, ast.ImportFrom) and node.module is not None:
                    imported_names = (node.module, *(alias.name for alias in node.names))
                for imported_name in imported_names:
                    if (
                        node not in allowed_activation_type_imports
                        and node not in allowed_runtime_observation_imports
                        and imported_name.startswith(forbidden_import_prefixes)
                    ):
                        offenders.append(
                            f"{source_name} imports {imported_name} on line {node.lineno}"
                        )
                identifier: str | None = None
                if isinstance(node, ast.Name):
                    identifier = node.id
                elif isinstance(node, ast.Attribute):
                    identifier = node.attr
                elif isinstance(node, ast.arg):
                    identifier = node.arg
                if identifier is not None:
                    matched_fragments = tuple(
                        fragment
                        for fragment in forbidden_identifier_fragments
                        if fragment in identifier.casefold()
                    )
                    if not (
                        matched_fragments == ("mounted_runtime",)
                        and (source_name, node.lineno) in exact_mounted_runtime_method_locations
                    ):
                        for _fragment in matched_fragments:
                            offenders.append(
                                f"{source_name} references {identifier} on line {node.lineno}"
                            )
                if isinstance(node, ast.Call):
                    callee_name = (
                        node.func.id
                        if isinstance(node.func, ast.Name)
                        else node.func.attr
                        if isinstance(node.func, ast.Attribute)
                        else None
                    )
                    if callee_name in forbidden_calls:
                        offenders.append(f"{source_name} calls {callee_name} on line {node.lineno}")
        self.assertEqual(offenders, [])
