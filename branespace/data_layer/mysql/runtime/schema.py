"""The exact MySQL managed lifecycle resource, installed with the native schema."""

from hashlib import sha256

from branespace.data_layer.common.native_files import resources

SCHEMA = (
    resources.files("branespace.data_layer.mysql.migrations")
    .joinpath("baseline/0008_management.sql")
    .read_text(encoding="utf-8")
)
SCHEMA_CHECKSUM = sha256(SCHEMA.encode("utf-8")).hexdigest()
