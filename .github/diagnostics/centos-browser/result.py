"""Read the successful guest's public observations back into the artifact."""

import json
import sys
from pathlib import Path

log, directory = map(Path, sys.argv[1:])
records = [
    json.loads(line.removeprefix("CENTOS_OBSERVATION "))
    for line in log.read_text().splitlines()
    if line.startswith("CENTOS_OBSERVATION ")
]
assert len(records) == 1
record = records[0]
assert record["source"] == "547651f1fb5b4339e94a157d846c549d11f8f4ad"
assert (
    record["uid"] > 0
    and record["host"]["architecture"] == record["browser"]["architecture"] == "x86_64"
)
assert [r["request"] for r in record["features"]] == ["first", "second"]
for name, data in (
    ("observation", record),
    ("host", record["host"]),
    ("browser", record["browser"]),
):
    with (directory / (name + ".json")).open("x") as output:
        json.dump(data, output, sort_keys=True, indent=2)
        output.write("\n")
