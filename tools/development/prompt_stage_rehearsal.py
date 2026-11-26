"""Restore fixed homes and time synthetic prompts through the final answer.

Seed: python -m tools.development.prompt_stage_rehearsal seed /private/tmp/brane-fixed-homes
Run:  python -m tools.development.prompt_stage_rehearsal run /private/tmp/brane-fixed-homes --scale large
Each run restores the same bytes and uses a fresh process and loopback model.
"""

import argparse
import json
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action", choices=("seed", "short", "run", "child", "matrix", "oracle-reference")
    )
    parser.add_argument("root", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--scale", choices=("small", "large", "short"), default="small")
    parser.add_argument("--samples", type=int, default=1)
    parser.add_argument(
        "--scenario",
        choices=("fixed_basic", "fixed_tools", "routed_plain", "routed_mcp"),
        default="fixed_basic",
    )
    parser.add_argument("--entrypoint", choices=("queued", "direct"), default="queued")
    parser.add_argument("--catalog-state", choices=("fresh", "restored"), default="fresh")
    parser.add_argument("--role-set", choices=("tools", "full"), default="tools")
    parser.add_argument("--prompts", type=int, choices=(1, 2), default=1)
    parser.add_argument("--approval-delay", type=int, choices=(0, 10), default=0)
    parser.add_argument("--timer-mode", choices=("full", "minimal"), default="full")
    args = parser.parse_args()
    if not 1 <= args.samples <= 4:
        parser.error("Use one to four samples.")
    if args.action in {"matrix", "oracle-reference"}:
        from tests.support.agents.performance.runner import measure_matrix, measure_oracle_reference

        if args.output is None:
            parser.error("Matrix verification requires an output directory.")
        run_matrix = (
            measure_oracle_reference if args.action == "oracle-reference" else measure_matrix
        )
        result = run_matrix(args.root, args.output)
        print(json.dumps(result, indent=2, sort_keys=True))
        raise SystemExit(1 if result["failures"] else 0)
    if args.action in {"seed", "short"}:
        from tests.support.agents.performance.seed import add_short_history, build

        build_fixture = build if args.action == "seed" else add_short_history
        result = build_fixture(
            args.root, progress=lambda value: print(json.dumps(value), flush=True)
        )
    else:
        from tests.support.agents.performance.runner import measure, measure_child

        options = dict(
            scenario=args.scenario,
            entrypoint=args.entrypoint,
            catalog_state=args.catalog_state,
            role_set=args.role_set,
            prompts=args.prompts,
            approval_delay=args.approval_delay,
            timer_mode=args.timer_mode,
        )
        result = (
            measure_child(args.root, **options)
            if args.action == "child"
            else measure(args.root, scale=args.scale, samples=args.samples, **options)
        )
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
