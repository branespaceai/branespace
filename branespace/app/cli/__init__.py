"""Human-facing command-line adapters."""

import argparse
from pathlib import Path


def add_home_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--home",
        type=Path,
        default=None,
        help="Override the Branespace home directory.",
    )
