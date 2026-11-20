"""Adapter-owned transaction observations; no domain policy or authority."""


from operator import is_, itemgetter


class ImplementationBindings(tuple):
    """Immutable selectors for code, with no transaction or application values."""

    def __new__(cls, bindings):
        original = super().__new__(cls, bindings)
        groups = {}
        for namespace, name, expected in original:
            _, names, values = groups.setdefault(id(namespace), (namespace, [], []))
            names.append(name)
            values.append(expected)
        original._groups = tuple((namespace, itemgetter(*names), tuple(values))
                                 for namespace, names, values in groups.values())
        return original

    def current(self):
        try:
            for namespace, read, expected in self._groups:
                values = read(namespace)
                if len(expected) == 1:
                    if values is not expected[0]:
                        return False
                elif not all(map(is_, values, expected, strict=True)):
                    return False
        except KeyError:
            return False
        return True
