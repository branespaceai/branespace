"""Narrow, revocable callbacks for the selected compaction capability only."""

from types import MappingProxyType

from branespace.kernel.services.capabilities.context_compaction import CompactionOperation


class CompactionProviderContext:
    __slots__ = ("_call", "plugin_settings", "_summary_limit")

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

        def dispatch(value):
            name, args, kwargs = value
            result = methods[name](*args, **kwargs)
            if name == "configure":
                self._summary_limit = operation.summary_output_limit
            return result

        self._call = operation_scope.register(
            dispatch, unavailable_message="compaction unavailable"
        )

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
