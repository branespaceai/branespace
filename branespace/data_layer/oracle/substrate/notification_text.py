"""Distinguish empty notification CLOBs from SQL NULL in Oracle readbacks."""

OPTIONAL_TEXT_LOBS = ("source_scope", "release_id", "body")


def notification_lob_lengths(*, prefix=""):
    return tuple(
        f"DBMS_LOB.GETLENGTH(n.{name}) AS {prefix}{name}_length" for name in OPTIONAL_TEXT_LOBS
    )


def restore_empty_notification_text(fields, row, *, prefix=""):
    # With fetch_lobs=False the driver can return None for both an empty CLOB
    # and SQL NULL. Only the former has a native length of zero.
    for name in OPTIONAL_TEXT_LOBS:
        if fields[name] is None and row.get(f"{prefix}{name}_length") == 0:
            fields[name] = ""
