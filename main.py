#!/usr/bin/env python3
"""Run the benchmark from a checkout: `python main.py ...` (same as `mtgbench ...`)."""

# Re-export the CLI's names so `import main; main.parse_args()` keeps working.
from multiturn_games_benchmark.cli import *  # noqa: F401,F403
from multiturn_games_benchmark.cli import main

if __name__ == "__main__":
    main()
