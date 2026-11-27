"""PostgreSQL-owned non-secret destination fields for native setup."""

from branespace.plugin_api.infrastructure.setup_fields_v1 import StorageSetupField

_CONNECTION_FIELDS = (
    StorageSetupField(
        "host",
        "Database host",
        "text",
        "",
        limit=253,
        help=(
            "Host name or IP address of the database server, without a URL scheme or port. It "
            "must match the server certificate. Use localhost only when the database runs on "
            "this computer."
        ),
        section="connection",
    ),
    StorageSetupField(
        "port",
        "Database port",
        "integer",
        5432,
        minimum=1,
        maximum=65535,
        help=(
            "Port of the database listener. Use the TLS-enabled connection details supplied by "
            "your database administrator."
        ),
        section="connection",
    ),
    StorageSetupField(
        "database",
        "Database name",
        "text",
        "",
        limit=63,
        help=(
            "Name of the existing PostgreSQL database, such as branespace. Have its "
            "administrator provision a dedicated Core schema and the two accounts before "
            "continuing."
        ),
        section="connection",
    ),
    StorageSetupField(
        "namespace",
        "Core namespace",
        "text",
        "",
        limit=63,
        help=(
            "The dedicated PostgreSQL schema for this Core, such as brane_core. It separates "
            "Core tables from other applications in the same database. Use the schema assigned "
            "by your administrator."
        ),
        section="accounts",
    ),
    StorageSetupField(
        "runtime_user",
        "Runtime account",
        "text",
        "",
        limit=63,
        help=(
            "An existing, dedicated database account for everyday reads and writes. It must be "
            "different from the migration account and must not have administrator or "
            "schema-changing privileges. Branespace does not create login accounts."
        ),
        section="accounts",
    ),
    StorageSetupField(
        "operator_user",
        "Migration account",
        "text",
        "",
        limit=63,
        help=(
            "An existing, separate account allowed to create and update Core tables during "
            "setup and maintenance. Its password is kept in the OS vault and is not used for "
            "everyday Core operations."
        ),
        section="accounts",
    ),
)


def setup_fields(*, personal=False):
    from branespace.data_layer.common.transport.security import setup_fields as security_fields

    return _CONNECTION_FIELDS + security_fields(personal=personal)


SETUP_FIELDS = setup_fields()
