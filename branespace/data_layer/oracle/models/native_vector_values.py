"""Exact dense float32 values at the native Oracle driver boundary."""

import sys
from array import array

from branespace.kernel.ports.relevance.message_vectors import MessageVectorStorageError


def to_native(raw):
    value = array("f")
    if value.itemsize != 4:
        raise MessageVectorStorageError("Native vector representation is unavailable.")
    value.frombytes(raw)
    if sys.byteorder != "little":
        value.byteswap()
    return value


def from_native(value):
    if type(value) is not array or value.typecode != "f" or value.itemsize != 4:
        raise MessageVectorStorageError("Stored native vector representation differs.")
    if sys.byteorder != "little":
        value = array("f", value)
        value.byteswap()
    return value.tobytes()


def from_payload(value):
    """Artifact BLOBs preserve the original float32 encoding exactly."""
    if type(value) is not bytes or not 4 <= len(value) <= 8192 * 4 or len(value) % 4:
        raise MessageVectorStorageError("Stored vector artifact payload differs.")
    return value
