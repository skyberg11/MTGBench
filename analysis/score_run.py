"""Score result files written by `mtgbench` runs with the paper's formulas.

`python -m analysis.reproduce` scores the released results under `results/`.
This command scores the raw JSON that a local `mtgbench` run writes (under
`results/` with a timestamped name, or to `JSON_OUTPUT_FILE`), so a new model
can be compared with the summary table without converting its output first.

    python -m analysis.score_run run1.json run2.json --language en
"""

import argparse
import json
import sys
from pathlib import Path

from .aggregate import bca_mean_ci
from .load_results import load_baselines
from .scoring import score_episode

# `game_type` written by the environments -> game identifier used in the paper.
GAME_TYPES = {
    "wordle": "wordle",
    "cities": "word_chain",
    "danetka": "situation_puzzles",
    "twenty_questions": "twenty_questions",
    "field_of_miracles": "wheel_of_fortune",
    "twenty_features": "twenty_features",
    "alias": "alias",
}


def score_run(path, baselines, language, *, resamples=10000, seed=42):
    run = json.loads(Path(path).read_text(encoding="utf-8"))
    game_type = run.get("metadata", {}).get("game_type") or run["statistics"]["game_type"]
    game = GAME_TYPES.get(game_type)
    if game is None:
        raise ValueError(f"{path}: unknown game_type {game_type!r}")
    scores, wins, invalid, incomplete = [], [], 0, 0
    for g in run["games"]:
        # Same rule as load_results: only finished episodes are scored. The
        # 20 Features runner leaves exhausted games in_progress.
        exhausted = (
            game == "twenty_features"
            and g.get("status") == "in_progress"
            and g["total_moves"] == 20
            and not g["won"]
        )
        if g.get("status") not in {"won", "lost"} and not exhausted:
            incomplete += 1
            continue
        episode = {
            "game": game,
            "turns": g["total_moves"],
            "won": g["won"],
            "language": (g.get("metadata") or {}).get("language", language),
            "target": g.get("target") or "",
        }
        try:
            scores.append(score_episode(episode, baselines))
        except ValueError:
            invalid += 1
            continue
        wins.append(1.0 if g["won"] else 0.0)
    if not scores:
        raise ValueError(f"no scorable episodes ({incomplete} incomplete, {invalid} unscorable)")
    score = bca_mean_ci(scores, resamples=resamples, seed=seed)
    win_rate = bca_mean_ci(wins, resamples=resamples, seed=seed)
    meta = run.get("metadata", {})
    return {
        "file": str(path),
        "model": meta.get("model_name") or run["statistics"].get("model_name"),
        "game": game,
        "n": len(scores),
        "unscorable": invalid,
        "incomplete": incomplete,
        "score": score,
        "win_rate": win_rate,
        "prompt_tokens": meta.get("prompt_tokens"),
        "completion_tokens": meta.get("completion_tokens"),
        "cost": meta.get("cost"),
    }


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("files", nargs="+", type=Path, help="Result JSON files from mtgbench")
    parser.add_argument(
        "--language",
        choices=("en", "ru"),
        default="en",
        help="Language of the runs, when the episodes do not record it",
    )
    parser.add_argument(
        "--repo-root", type=Path, default=Path(__file__).resolve().parents[1]
    )
    parser.add_argument("--resamples", type=int, default=10000)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--json", action="store_true", help="Print one JSON object per file")
    args = parser.parse_args()

    baselines = load_baselines(args.repo_root.resolve())
    print_table = not args.json
    if print_table:
        print("| Model | Game | N | Score [95% CI] | Win rate [95% CI] | File |")
        print("| --- | --- | --- | --- | --- | --- |")
    failed = False
    for path in args.files:
        try:
            row = score_run(
                path, baselines, args.language, resamples=args.resamples, seed=args.seed
            )
        except (ValueError, KeyError, json.JSONDecodeError) as e:
            print(f"error: {path}: {e}", file=sys.stderr)
            failed = True
            continue
        if args.json:
            print(json.dumps(row, ensure_ascii=False))
            continue
        s, w = row["score"], row["win_rate"]
        skipped = [
            f"{row[k]} {k}" for k in ("incomplete", "unscorable") if row[k]
        ]
        n = f"{row['n']}" + (f" ({', '.join(skipped)})" if skipped else "")
        print(
            f"| {row['model']} | {row['game']} | {n} "
            f"| {s[0]:.3f} [{s[1]:.3f}, {s[2]:.3f}] "
            f"| {w[0]:.3f} [{w[1]:.3f}, {w[2]:.3f}] | {path.name} |"
        )
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
