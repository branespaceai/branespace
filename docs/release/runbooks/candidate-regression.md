# Candidate regression checks

Push a prepared Core commit to a branch under `candidate/`, such as `candidate/0.1.1`. GitHub runs **Candidate regression** for the pushed commit. To run it manually, use **Actions → Candidate regression → Run workflow** and select the branch. A newer push on the same branch cancels its superseded run.

Four jobs split the fast tests by module. A fifth runs the focused integration tests. They can run concurrently, and a failure in one leaves the others running. All five must pass for the same Core and Plugins revisions.

Each job checks out both complete Git histories. Like the Core golden smoke job, it selects a public Plugins commit from `docs/release/locks/<Core version>/official-plugin-archives.json` or the reviewed override in `tools/development/hosted_ci_lanes.py`. It uses Core’s Python version, installs the macOS arm64 development lock and builds Core from the selected commit for tests that start isolated child processes.

The GitHub summary lists both commits, selected test counts and checksums, tests run, skip reports and elapsed test time. Individual results appear in the logs. A skipped class or module can produce one skip report for several selected IDs.

Before publishing, check the result against the Core and Plugins revisions selected for delivery. Pull requests retain their existing quick checks. The full extended suite and release qualification have separate entry points. [Candidate workflow](../../../.github/workflows/candidate.yml)
