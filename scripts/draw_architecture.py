"""Draw the architecture diagram: uv run python scripts/draw_architecture.py
Writes docs/report/architecture.png (README, slides) and architecture.svg."""

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle

OUT = Path(__file__).resolve().parents[1] / "docs" / "report"
plt.rcParams["font.family"] = ["Helvetica", "Arial", "DejaVu Sans"]
fig, ax = plt.subplots(figsize=(12.4, 6.4), dpi=200)
ax.set_xlim(0, 12.4)
ax.set_ylim(0, 6.4)
ax.axis("off")


def box(x, y, w, title, sub):
    ax.add_patch(Rectangle((x - w / 2, y - 0.5), w, 1.0, fill=False, lw=1.6))
    ax.text(x, y + 0.15, title, ha="center", va="center", fontsize=13, fontweight="bold")
    ax.text(x, y - 0.22, sub, ha="center", va="center", fontsize=10)


def arrow(a, b, text="", at=None, both=False):
    ax.annotate("", xy=b, xytext=a, arrowprops={"arrowstyle": "<|-|>" if both else "-|>", "lw": 1.4,
                                                "color": "black", "shrinkA": 0, "shrinkB": 0})
    if text:
        x, y = at or ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
        ax.text(x, y, text, ha="center", va="center", fontsize=10,
                bbox={"facecolor": "white", "edgecolor": "none", "pad": 1.5})


ax.add_patch(Rectangle((2.3, 0.25), 6.75, 5.9, fill=False, lw=1.4, ls=(0, (5, 4))))
ax.text(2.45, 5.92, "Google Cloud VM (Docker Compose)", fontsize=10.5, va="center")

box(1.0, 5.0, 1.7, "Reviewer", "web browser")
box(3.65, 5.0, 2.1, "Web app", "React + TypeScript")
box(6.9, 5.0, 2.7, "API + MCP tools", "FastAPI, Tesseract OCR")
box(11.2, 5.0, 1.9, "Cloud Storage", "PDF files")
box(3.65, 3.0, 2.1, "Outbox relay", "Python")
box(6.45, 3.0, 1.8, "PostgreSQL", "cases, results")
box(3.65, 1.0, 2.1, "RabbitMQ", "job queue")
box(6.9, 1.0, 2.7, "Agent workers", "Python, 1 or more copies")
box(11.2, 1.0, 1.9, "Gemini API", "hosted AI model")

arrow((1.85, 5.0), (2.6, 5.0))
arrow((4.7, 5.0), (5.55, 5.0), "REST", (5.12, 5.22))
arrow((8.25, 5.0), (10.25, 5.0), "save PDF", (9.65, 5.22))
arrow((6.45, 4.5), (6.45, 3.5), "1. new case\nversion + job")
arrow((5.55, 3.0), (4.7, 3.0), "2. new\njobs", (5.12, 3.34))
arrow((3.65, 2.5), (3.65, 1.5), "3. send job")
arrow((4.7, 1.0), (5.55, 1.0), "4. deliver", (5.12, 1.22))
arrow((7.85, 1.5), (7.85, 4.5), "5a. tool\ncalls", (8.33, 3.0), both=True)
arrow((8.25, 1.0), (10.25, 1.0), "5b. ask\nmodel", (9.65, 1.34))
arrow((6.45, 1.5), (6.45, 2.5), "6. save result")

for ext in ("png", "svg"):
    fig.savefig(OUT / f"architecture.{ext}", bbox_inches="tight", pad_inches=0.1, facecolor="white")
