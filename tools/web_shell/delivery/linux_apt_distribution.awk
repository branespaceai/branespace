# Read only the two os-release identifiers used to select an authenticated feed.
/^(ID|VERSION_ID)=/ {
    name = substr($0, 1, index($0, "=") - 1)
    value = substr($0, index($0, "=") + 1)
    quote = substr(value, 1, 1)
    if (quote == "\"" || quote == sprintf("%c", 39)) {
        if (length(value) < 2 || substr(value, length(value), 1) != quote) bad = 1
        value = substr(value, 2, length(value) - 2)
    }
    if (value !~ /^[a-z0-9][a-z0-9._-]*$/ || name in values) bad = 1
    values[name] = value
}
END {
    if (bad || !("ID" in values) || !("VERSION_ID" in values)) exit 1
    print values["ID"] "/" values["VERSION_ID"]
}
