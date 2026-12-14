# Candidate regression checks

Push a prepared Core commit to a branch under `candidate/`, such as `candidate/0.1.1`. GitHub runs **Candidate regression** for the pushed commit. To run it manually, use **Actions → Candidate regression → Run workflow** and select the branch. A newer push on the same branch cancels its superseded run.

The job checks out both complete Git histories. It uses the same public Plugins commit as the Core golden smoke job. Both read `docs/release/locks/<Core version>/official-plugin-archives.json` and use the reviewed development revision in `tools/development/hosted_ci_lanes.py` when one is listed for this Core version. That revision must be available to an anonymous clone. It uses the Core checkout’s Python version, installs the macOS arm64 development lock and builds Core from the selected commit for tests that start isolated child processes.

The GitHub run identifies the Core and Plugins commits. Each tier reports its selected test IDs, tests run and skip reports. The individual test lines distinguish passes, skipped tests, failures and errors. A skipped class or module can produce one skip report for several selected IDs. A failure in the fast tier still allows the focused integration result to be collected when setup succeeded.

Before publishing, check the result against the Core and Plugins revisions selected for delivery. Pull requests retain their existing quick checks. The full extended suite and release qualification have separate entry points. [Candidate workflow](../../../.github/workflows/candidate.yml)
