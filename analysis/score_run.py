"""Score result files written by `mtgbench` runs with the paper's formulas.

`python -m analysis.reproduce` scores the released results under `results/`.
This command scores the raw JSON that a local `mtgbench` run writes (under
`results/` with a timestamped name, or to `JSON_OUTPUT_FILE`), so a new model
can be compared with the summary table without converting its output first.

    python -m analysis.score_run run1.json run2.json --language en
"""

import argparse
import json
import re
import sys
from pathlib import Path

import numpy as np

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


def _mean_ci(scores, wins, *, resamples, seed):
    """Means with 95% percentile-bootstrap intervals, resampled as aggregate() does."""
    values = np.array([scores, wins], dtype=float).T
    rng = np.random.default_rng(seed)
    draws = np.empty((resamples, 2))
    for start in range(0, resamples, 1000):
        stop = min(start + 1000, resamples)
        draws[start:stop] = values[
            rng.integers(0, len(values), (stop - start, len(values)))
        ].mean(axis=1)
    low, high = np.quantile(draws, [0.025, 0.975], axis=0)
    mean = values.mean(axis=0)
    return tuple(tuple(float(x) for x in (mean[i], low[i], high[i])) for i in (0, 1))


def score_run(path, baselines, language, *, resamples=10000, seed=42):
    run = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(run, dict) or not isinstance(run.get("games"), list):
        raise ValueError("not an mtgbench result file")
    meta = run.get("metadata") or {}
    game_type = meta.get("game_type") or run["statistics"]["game_type"]
    game = GAME_TYPES.get(game_type)
    if game is None:
        raise ValueError(f"{path}: unknown game_type {game_type!r}")
    scores, wins, languages, incomplete = [], [], set(), 0
    for g in run["games"]:
        # Same rule as load_results: only finished episodes are scored. The
        # 20 Features runner leaves exhausted games in_progress.
        exhausted = (
            game == "twenty_features"
            and g.get("status") == "in_progress"
            and g["total_moves"] == 20
            and not g["won"]
        )
        g_meta = g.get("metadata") or {}
        # An episode that stopped on an exception is incomplete whatever its
        # status says (20 Questions reports a crashed episode as won).
        if g_meta.get("error") or (g.get("status") not in {"won", "lost"} and not exhausted):
            incomplete += 1
            continue
        if not exhausted and (g.get("status") == "won") != bool(g.get("won")):
            raise ValueError(f"episode {g.get('game_id')}: status {g.get('status')!r} but won={g.get('won')!r}")
        target = g.get("target") or ""
        episode = {
            "game": game,
            "turns": g["total_moves"],
            "won": g["won"],
            # Wheel of Fortune does not record its language; a Cyrillic target
            # is Russian whatever --language says.
            "language": g_meta.get("language")
            or ("ru" if re.search("[а-яё]", target, re.IGNORECASE) else language),
            "target": target,
        }
        try:
            scores.append(score_episode(episode, baselines))
        except ValueError as e:
            # Like load_results, fail instead of skipping: dropping only the
            # episodes without a baseline (won games on a custom word list)
            # would bias both the score and the win rate.
            raise ValueError(f"episode {g.get('game_id')} cannot be scored: {e}") from e
        wins.append(1.0 if g["won"] else 0.0)
        languages.add(episode["language"])
    if not scores:
        raise ValueError(f"no finished episodes ({incomplete} incomplete)")
    score, win_rate = _mean_ci(scores, wins, resamples=resamples, seed=seed)
    return {
        "file": str(path),
        "model": meta.get("model_name") or run["statistics"].get("model_name"),
        "game": game,
        "language": ",".join(sorted(languages)),
        "n": len(scores),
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
    if args.resamples < 1:
        parser.error("--resamples must be positive")

    baselines = load_baselines(args.repo_root.resolve())
    print_table = not args.json
    if print_table:
        print("| Model | Game | Language | N | Score [95% CI] | Win rate [95% CI] | File |")
        print("| --- | --- | --- | --- | --- | --- | --- |")
    failed = False
    for path in args.files:
        try:
            row = score_run(
                path, baselines, args.language, resamples=args.resamples, seed=args.seed
            )
        except (OSError, ValueError, KeyError, TypeError) as e:
            print(f"error: {path}: {e}", file=sys.stderr)
            failed = True
            continue
        if args.json:
            print(json.dumps(row, ensure_ascii=False))
            continue
        s, w = row["score"], row["win_rate"]
        n = f"{row['n']}" + (f" ({row['incomplete']} incomplete)" if row["incomplete"] else "")
        print(
            f"| {row['model']} | {row['game']} | {row['language']} | {n} "
            f"| {s[0]:.3f} [{s[1]:.3f}, {s[2]:.3f}] "
            f"| {w[0]:.3f} [{w[1]:.3f}, {w[2]:.3f}] | {path.name} |"
        )
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
