"""Charts for a load test result.

    uv run python experiments/load/plot_load.py experiments/results/<time>_load.json [more files]

Several files are combined (for example a later run with more workers). Writes four
PNG files named after the first file (throughput, review time, queue, CPU) and prints
the same numbers as a table.
"""

from __future__ import annotations

import json
import sys
from collections import defaultdict
from pathlib import Path
from statistics import mean

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

INK, MUTED, GRID, AXIS = "#191919", "#666666", "#e7e7e7", "#c2c2c2"
BLUE, ORANGE = "#257de0", "#f47230"
STEPS = ["#84b9f3", "#6aabf1", "#519ced", "#257de0", "#1b64be", "#0f4a96", "#0e3d7e"]  # fewest to most workers
SERVICES = {"api": ("API + MCP tools", BLUE), "worker": ("all workers", ORANGE),
            "postgres": ("PostgreSQL", "#00b894"), "rabbitmq": ("RabbitMQ", "#f2a600"),
            "relay": ("relay", "#ee7fac")}


def new_chart(title: str, xlabel: str, ylabel: str):
    fig, ax = plt.subplots(figsize=(7, 4.2), dpi=160)
    ax.set_title(title, loc="left", color=INK, fontsize=12, pad=12)
    ax.set_xlabel(xlabel, color=MUTED)
    ax.set_ylabel(ylabel, color=MUTED)
    ax.tick_params(colors=MUTED, length=0)
    ax.grid(axis="y", color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.spines["bottom"].set_color(AXIS)
    return fig, ax


def line(ax, x, y, color, label=None):
    ax.plot(x, y, color=color, linewidth=2, marker="o", markersize=7, markeredgecolor="white",
            markeredgewidth=1.5, label=label, solid_capstyle="round")


def save(fig, ax, path: Path, legend: bool = True) -> None:
    ax.set_ylim(0, ax.get_ylim()[1] * 1.08)
    if legend:
        ax.legend(frameon=False, labelcolor=MUTED, fontsize=9)
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)
    print(f"  {path.name}")


def busy_cpu(run: dict) -> dict[str, float]:
    """Average CPU per service in the middle of the run (no start-up, no tail)."""
    samples = [s for s in run["cpu_percent"] if 0.1 * run["seconds"] <= s["t"] <= 0.9 * run["seconds"]]
    samples = samples or run["cpu_percent"]
    return {svc: mean(s.get(svc, 0) for s in samples) for svc in SERVICES} if samples else {}


def main() -> None:
    src = Path(sys.argv[1])
    runs = [r for f in sys.argv[1:] for r in json.loads(Path(f).read_text())["runs"]]
    by_workers: dict[int, list[dict]] = defaultdict(list)
    for r in runs:
        by_workers[r["workers"]].append(r)
    counts = sorted(by_workers)
    x = counts

    def avg(get) -> list[float]:
        return [mean(get(r) for r in by_workers[n]) for n in counts]

    speed = avg(lambda r: r["reviews_per_minute"])
    p50 = avg(lambda r: r["review_only_s"]["p50"])
    p95 = avg(lambda r: r["review_only_s"]["p95"])
    cpu = {n: [busy_cpu(r) for r in by_workers[n]] for n in counts}
    cpu_avg = {svc: [mean(c.get(svc, 0) for c in cpu[n]) for n in counts] for svc in SERVICES}

    print(f"{'workers':>7} {'reviews/min':>12} {'vs ideal':>9} {'p50 s':>7} {'p95 s':>7}   CPU % "
          + " ".join(f"{s:>8}" for s in SERVICES))
    for i, n in enumerate(counts):
        ideal = speed[0] * n / counts[0]
        print(f"{n:>7} {speed[i]:>12.1f} {speed[i] / ideal:>9.0%} {p50[i]:>7.2f} {p95[i]:>7.2f}         "
              + " ".join(f"{cpu_avg[s][i]:>8.0f}" for s in SERVICES))

    def path(name: str) -> Path:
        return src.with_name(f"{src.stem}_{name}.png")

    def worker_axis(ax) -> None:
        ax.set_xticks(x, [str(n) for n in counts])

    fig, ax = new_chart("Reviews per minute by number of workers", "workers", "reviews per minute")
    ax.plot(x, [speed[0] * n / counts[0] for n in counts], color=AXIS, linewidth=2, label="perfect scaling")
    line(ax, x, speed, BLUE, "measured (average of the runs)")
    ax.annotate(f"{speed[-1]:.0f}", (x[-1], speed[-1]), xytext=(0, -16), textcoords="offset points",
                ha="center", color=INK)
    worker_axis(ax)
    save(fig, ax, path("throughput"))

    fig, ax = new_chart("Time for one review, without waiting in the queue", "workers", "seconds")
    line(ax, x, p50, BLUE, "typical (p50)")
    line(ax, x, p95, ORANGE, "slowest 5% start here (p95)")
    worker_axis(ax)
    save(fig, ax, path("review_time"))

    fig, ax = new_chart("Jobs waiting in the queue (first run)", "seconds since the jobs were sent", "jobs waiting")
    for i, n in enumerate(counts):
        q = [s for s in by_workers[n][0]["queue"] if s["waiting"] is not None]
        color = STEPS[round(i * (len(STEPS) - 1) / max(len(counts) - 1, 1))]
        ax.plot([s["t"] for s in q], [s["waiting"] for s in q], color=color, linewidth=2,
                label=f"{n} worker{'s' if n > 1 else ''}")
    save(fig, ax, path("queue"))

    fig, ax = new_chart("CPU use by service (100% = one processor core)", "workers", "CPU %")
    for svc, (name, color) in SERVICES.items():
        line(ax, x, cpu_avg[svc], color, name)
    ax.axhline(100, color=AXIS, linewidth=1.5, zorder=1)
    ax.annotate("one full core: about the limit for one Python process", (x[0], 100), xytext=(0, 4),
                textcoords="offset points", color=MUTED, fontsize=9)
    worker_axis(ax)
    save(fig, ax, path("cpu"))


if __name__ == "__main__":
    main()
