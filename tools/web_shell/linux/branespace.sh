#!/bin/sh
# GNU coreutils resolves the launcher itself, including links from PATH. Keep
# the application paired with its bundled interpreter after relocation.
fail() {
    printf '%s\n' "$1" >&2
    exit 126
}

launcher=$(/usr/bin/readlink -e -- "$0") ||
    fail 'Branespace could not locate its command launcher.'
case "$launcher" in
    */bin/branespace) application=${launcher%/bin/branespace} ;;
    *) fail 'Keep the branespace command inside its complete application; link to it instead of copying it.' ;;
esac
test -n "$application" && test -x "$application/runtime/bin/python3.14" ||
    fail "Branespace's bundled Python runtime is missing. Restore or reinstall the complete application."

# exec retains terminal IO, signals, exit status and the caller's working
# directory. Isolated Python ignores host Python packages and PYTHON* variables.
exec "$application/runtime/bin/python3.14" -I -B -m branespace "$@"
