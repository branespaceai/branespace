"""Narrow, revocable callbacks for the selected compaction capability only."""

from types import FunctionType, MappingProxyType

from branespace.kernel.services.capabilities.context_compaction import CompactionOperation

from .dtos import RuntimeConnectionResolutionError
from .queries import _same_authority_guard

_OPERATION_METHODS = tuple(
    (name, method)
    for name, method in vars(CompactionOperation).items()
    if type(method) is FunctionType
)


def _original_operation(operation):
    instance, methods = vars(operation), vars(type(operation))
    return all(
        name not in instance and methods.get(name) is original
        for name, original in _OPERATION_METHODS
    )


class CompactionProviderContext:
    __slots__ = ("_call", "plugin_settings", "_summary_limit", "_unit_metadata")

    def __init__(self, operation, operation_scope):
        if type(operation) is not CompactionOperation:
            raise TypeError("invalid compaction operation")
        self.plugin_settings = MappingProxyType(dict(operation.plugin_settings))
        self._summary_limit = None
        methods = {
            "configure": operation.configure_policy,
            "measure": operation.measure,
            "request_size": operation.request_size,
            "started": operation.started,
            "is_compactable": operation.is_compactable,
            "is_splittable": operation.is_splittable,
            "summary_fits": operation.summary_fits,
            "summarize": operation.summarize,
            "split": operation.split,
            "fail": operation.fail,
            "omit_prefix": operation.omit_prefix,
        }
        authority_owner = operation._require_current if _original_operation(operation) else None
        # These values are supplied with this exact invocation, like settings.
        # They contain no source text, source identities or permission verdict.
        # Keep the host's copy private from any replacement of the public view.
        metadata = (
            MappingProxyType(
                {
                    unit.handle: MappingProxyType(
                        {
                            "source_bytes": unit.text_bytes,
                            "compactable": unit.compactable,
                            "splittable": unit.splittable
                            and len(unit.sources) == 1
                            and unit.text_characters > 1,
                        }
                    )
                    for unit in operation._original
                }
            )
            if authority_owner is not None
            else MappingProxyType({})
        )
        self._unit_metadata = metadata

        def dispatch(value):
            if authority_owner is not None and (
                not _same_authority_guard(authority_owner, operation._require_current)
                or not _original_operation(operation)
            ):
                raise RuntimeConnectionResolutionError("compaction unavailable") from None
            name, args, kwargs = value
            if authority_owner is not None and name in {
                "request_size",
                "is_compactable",
                "is_splittable",
            }:
                handles = args[0] if name == "request_size" else (args[0],)
                units = operation._resolved_units(handles)
                if all(unit.handle in metadata for unit in units):
                    # Re-reading already supplied metadata is local. Scope,
                    # thread, reentry and live-handle checks still run. A new
                    # handle or customized callback retains ordinary authority.
                    if name == "request_size":
                        return sum(metadata[unit.handle]["source_bytes"] for unit in units)
                    return metadata[units[0].handle][name.removeprefix("is_")]
            result = methods[name](*args, **kwargs)
            if name == "configure":
                self._summary_limit = operation.summary_output_limit
            return result

        if authority_owner is None:
            self._call = operation_scope.register(
                dispatch, unavailable_message="compaction unavailable"
            )
        else:
            self._call = operation_scope.register_with_authority_owner(
                dispatch,
                authority_guard=authority_owner,
                unavailable_message="compaction unavailable",
            )

    @property
    def unit_metadata(self):
        """Immutable, content-free values supplied at admitted plugin dispatch."""
        return self._unit_metadata

    @property
    def summary_output_limit(self):
        return self._summary_limit

    def configure_policy(self, policy):
        return self._call(("configure", (policy,), {}))

    def measure(self, handles):
        return self._call(("measure", (handles,), {}))

    def request_size(self, handles):
        return self._call(("request_size", (handles,), {}))

    def started(self):
        return self._call(("started", (), {}))

    def is_compactable(self, handle):
        return self._call(("is_compactable", (handle,), {}))

    def is_splittable(self, handle):
        return self._call(("is_splittable", (handle,), {}))

    def summary_fits(self, handles, *, instructions, max_output_tokens):
        return self._call(
            (
                "summary_fits",
                (handles,),
                {
                    "instructions": instructions,
                    "max_output_tokens": max_output_tokens,
                },
            )
        )

    def summarize(self, handles, *, instructions, max_output_tokens):
        return self._call(
            (
                "summarize",
                (handles,),
                {
                    "instructions": instructions,
                    "max_output_tokens": max_output_tokens,
                },
            )
        )

    def split(self, handle):
        return self._call(("split", (handle,), {}))

    def omit_prefix(self, handles):
        return self._call(("omit_prefix", (handles,), {}))

    def fail(self, reason):
        return self._call(("fail", (reason,), {}))
