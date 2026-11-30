"""Callback-scoped view; owner and operation facts never come from a plugin."""

from branespace.kernel.ports.memory.corpus import MemoryCorpusSnapshot
from branespace.kernel.ports.memory.corpus_context import MemoryCorpusUnavailable


def unavailable():
    return MemoryCorpusUnavailable("Memory corpus operation is unavailable.")


class SelectedMemoryCorpusView:
    __slots__ = ("__dispatch",)

    def __init__(self, dispatch):
        self.__dispatch = dispatch

    def snapshot(self):
        return self.__dispatch("snapshot")

    def observation(self):
        return self.__dispatch("observation")

    def reserve(self):
        return self.__dispatch("reserve")

    def decline(self):
        return self.__dispatch("decline")

    def retain(self, *, generation, items):
        return self.__dispatch("retain", generation=generation, items=items)

    def retain_new(self, *, generation, items, equivalent_wordings):
        return self.__dispatch(
            "retain_new",
            generation=generation,
            items=items,
            equivalent_wordings=equivalent_wordings,
        )

    def read_page(self, *, after=None, limit=8):
        return self.__dispatch("read_page", after=after, limit=limit)

    def native_search_profile(self):
        return self.__dispatch("native_search_profile")

    def search_native(self, *, profile, query_f32le, limit=32):
        return self.__dispatch(
            "search_native", profile=profile, query_f32le=query_f32le, limit=limit
        )

    def __repr__(self):
        return "<scoped Memory corpus transaction>"


def dispatch_corpus(controller, session, scope, action, **kwargs):
    store, owner = session.memory_corpus, controller.owner
    if (
        controller.purpose == "observe"
        and controller.high_water is not None
        and action in ("reserve", "decline")
        and not kwargs
    ):
        mutate = getattr(type(store), "mutate_pinned_observation", None)
        if mutate is not None:
            result = mutate(
                store,
                action,
                owner=owner,
                observation=controller.observation,
                expected_generation_pin=controller.generation_pin,
                scope=scope,
            )
            if result is not NotImplemented:
                return result
    combined = NotImplemented
    if action == "observation" and controller.purpose == "observe":
        observe = getattr(type(store), "snapshot_with_observation", None)
        if observe is not None:
            combined = observe(
                store,
                owner=owner,
                observation_id=controller.observation.observation_id,
                expected_generation_pin=controller.generation_pin,
            )
    if combined is NotImplemented:
        snapshot = store.snapshot(owner=owner)
    else:
        snapshot, result = combined
    generation = snapshot.generation
    if (
        controller.purpose != "pin"
        and (None if generation is None else generation.generation_pin) != controller.generation_pin
    ):
        raise unavailable()
    if controller.high_water is None:
        controller.high_water = snapshot.high_water_sequence
    if action == "snapshot":
        return MemoryCorpusSnapshot(generation, controller.high_water)
    if action == "native_search_profile" and controller.purpose == "recall":
        if generation is None:
            raise unavailable()
        return store.native_search_profile(owner=owner, generation_pin=controller.generation_pin)
    if action in {"read_page", "search_native"} and controller.purpose == "recall":
        if generation is None:
            raise unavailable()
        return getattr(store, action)(
            owner=owner,
            generation_pin=controller.generation_pin,
            high_water_sequence=controller.high_water,
            exclude_causal_id=controller.causal_exclusion_id,
            **kwargs,
        )
    if controller.purpose != "observe":
        raise unavailable()
    if action == "observation":
        if combined is NotImplemented:
            result = store.read_receipt(
                owner=owner, observation_id=controller.observation.observation_id
            )
        if result is not None and result.identity != controller.observation:
            raise unavailable()
        return result
    if action == "retain_new" and not callable(getattr(store, "retain_new", None)):
        # A previously admitted storage implementation still owns ordinary retention.
        action = "retain"
        del kwargs["equivalent_wordings"]
    if action not in {"reserve", "decline", "retain", "retain_new"}:
        raise unavailable()
    return getattr(store, action)(
        owner=owner,
        observation=controller.observation,
        expected_generation_pin=controller.generation_pin,
        scope=scope,
        **kwargs,
    )
