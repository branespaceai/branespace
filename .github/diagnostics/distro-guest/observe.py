"""Observe actual CentOS host admission on the unchanged R&D source snapshot."""
import importlib.util
import json
import os
import sys
import tempfile
from pathlib import Path

fixture = Path(__file__).resolve().parents[1] / "linux-host-admission" / "probe.py"
spec = importlib.util.spec_from_file_location("pinned_probe", fixture)
probe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(probe)
with tempfile.TemporaryDirectory(prefix="rd-centos-native-") as work:
    probe.load_fixture(Path(work))
    facts = probe.run()
print("BRANESPACE_NATIVE_PROBE=" + json.dumps(facts, sort_keys=True), flush=True)
if not (facts["os"] == ["centos", "10"] and facts["kernel"][3] == sys.argv[1]
        and facts["identity_observation"]["nonroot_real_effective"]
        and facts["identity_observation"]["inh_perm_eff_amb_capabilities_empty"]
        and facts["core_host_principal"].get("matches_uname")
        and all(v is True for v in facts["synthetic_posix_primitives"].values())):
    raise SystemExit("Incomplete native CentOS host observation")
