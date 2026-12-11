"""Print the RL results as Markdown tables: the exact reference values, one
default training run, and every experiment.

    npm run rl-report            (or: python -m backend.rl_report)
    npm run rl-report -- 60000   sprints per experiment run (default 30000)

Everything is deterministic for the seeds used, so the tables can be
regenerated and compared. Nothing is read from or written to the live agent.
"""
from __future__ import annotations

import sys

from backend.engines import rl_train


def _row(*cells: object) -> str:
    return "| " + " | ".join(str(c) for c in cells) + " |"


def main(argv: list[str]) -> int:
    try:
        episodes = int(argv[0]) if argv else 30000
    except ValueError:
        print("usage: python -m backend.rl_report [sprints per experiment run]")
        return 2
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    ref = rl_train.references()
    print("## Reference values (exact)\n")
    print(_row("Policy", "Reward per push", "Incidents /100", "Blocked /100", "Safe blocked /100"))
    print(_row("---", "---:", "---:", "---:", "---:"))
    for name, key in (
        ("Always pass", "always_pass"), ("Always block", "always_block"), ("Random action", "random"),
        ("Decision matrix alone", "decision_matrix"), ("Hand-written rules (matrix + expert examples)", "rules"),
        ("Exact optimum, discount 0", "myopic"), (f"Exact optimum, discount {ref['gamma']}", "optimal"),
    ):
        ev = ref[key]
        print(_row(name, f"{ev['reward_per_push']:.3f}", f"{ev['incidents_per_100']:.1f}",
                   f"{ev['blocked_per_100']:.1f}", f"{ev['safe_blocked_per_100']:.1f}"))
    print(_row("Best possible over one sprint", f"{ref['ceiling']:.3f}", "", "", ""))

    print("\n## One training run with the default settings\n")
    for sprints in (rl_train.DEFAULTS["episodes"], 200_000):
        report = rl_train.train({"episodes": sprints}, detail=False).report
        final = report["final"]
        print(f"- {report['algorithm_name']}, {sprints:,} sprints, {report['took_ms']} ms: "
              f"{final['reward_per_push']:.3f} per push ({final['of_optimum'] * 100:.1f}% of the exact optimum), "
              f"{final['incidents_per_100']:.1f} incidents and {final['blocked_per_100']:.1f} blocks per 100 pushes, "
              f"{final['optimal_actions'] * 100:.0f}% of decisions matching the optimum, "
              f"value error {final['value_error']:.2f}.")

    for kind, sweep in rl_train.SWEEPS.items():
        result = rl_train.experiment(kind, {"episodes": episodes}, seeds=3)
        print(f"\n## {sweep['title']}: {sweep['question']}\n")
        print(f"{episodes:,} sprints per run, 3 seeds per row; everything else at its default.\n")
        print(_row(sweep["title"], "Reward per push (mean)", "Lowest to highest seed", "Incidents /100",
                   "Decisions matching optimum", "Value error", "Exact optimum", "Earned while training"))
        print(_row("---", "---:", "---:", "---:", "---:", "---:", "---:", "---:"))
        for arm in result["arms"]:
            print(_row(arm["label"], f"{arm['reward']:.3f}", f"{arm['reward_min']:.3f} to {arm['reward_max']:.3f}",
                       f"{arm['incidents']:.1f}", f"{arm['optimal_actions'] * 100:.0f}%",
                       f"{arm['value_error']:.2f}", f"{arm['exact_optimum']:.3f}", f"{arm['while_training']:.2f}"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
