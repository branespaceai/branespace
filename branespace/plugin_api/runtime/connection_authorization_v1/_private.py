"""Nonserializable base shared by operation-affine effect material."""


class _PrivateValue:
    __slots__ = ()

    def __repr__(self):
        return "<private authorization effect value>"

    def __reduce_ex__(self, protocol):
        raise TypeError("authorization_effect_value_not_serializable")

    def __copy__(self):
        raise TypeError("authorization_effect_value_not_copyable")

    def __deepcopy__(self, memo):
        raise TypeError("authorization_effect_value_not_copyable")
