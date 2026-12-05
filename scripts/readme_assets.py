"""Render the README's generated SVG assets from committed files, so every figure in them is traceable.

- docs/assets/scores.svg: out-of-sample micro F1 with 95% CIs, read from docs/bench/eval-*.json
  (the out-of-sample rows of the score table in docs/EVAL.md).
- docs/assets/demo.svg: an animated terminal that replays, abridged, the console output of a real
  cold `make run`, read from docs/bench/make-run-b57b74369718.txt. Every replayed line must occur
  verbatim in that file, or this script fails.

Run: python scripts/readme_assets.py
"""

from __future__ import annotations

import json
from html import escape
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BENCH = ROOT / "docs" / "bench"
ASSETS = ROOT / "docs" / "assets"
RUN_LOG = BENCH / "make-run-b57b74369718.txt"

# (label, eval file, pack): the out-of-sample rows of docs/EVAL.md, best first is not implied.
SCORES = (
    ("v4 (default) on blind2", "eval-v4-blind2-first-dc731273babc.json", "blind2"),
    ("v3 on blind2 (same calls)", "eval-v3-on-blind2-9a094d3d642d.json", "blind2"),
    ("v3 on blind", "eval-v3-blind-first-58870cb71ad8.json", "blind"),
    ("v1 on held-out (first score)", "eval-heldout-first-e0fe3c92ebd9.json", "heldout"),
)

THEME = """
  .bg { fill: #ffffff; } .fg { fill: #1f2328; } .mute { fill: #59636e; } .grid { stroke: #d1d9e0; }
  @media (prefers-color-scheme: dark) {
    .bg { fill: #0d1117; } .fg { fill: #e6edf3; } .mute { fill: #9198a1; } .grid { stroke: #3d444d; }
  }
  text { font-family: -apple-system, 'Segoe UI', Helvetica, Arial, sans-serif; }
"""


def pct(x: float) -> str:
    return f"{100 * x:.1f}"


def micro(file: str, pack: str) -> dict[str, float]:
    data = json.loads((BENCH / file).read_text(encoding="utf-8"))
    (entry,) = [p for p in data["packs"] if p["pack"] == pack]
    m = entry["eval"]["micro"]
    lo, hi = m["ci95"]["f1"]
    return {
        "f1": m["score"]["f1"],
        "lo": lo,
        "hi": hi,
        "p": m["score"]["precision"],
        "r": m["score"]["recall"],
    }


def scores_svg() -> str:
    width, left, span, row, top = 820, 250, 400, 52, 78
    height = top + row * len(SCORES) + 64
    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" role="img" aria-labelledby="t">',
        '<title id="t">Out-of-sample micro F1 with 95% confidence intervals</title>',
        f"<style>{THEME}</style>",
        f'<rect class="bg" width="{width}" height="{height}" rx="10"/>',
        '<text class="fg" x="24" y="34" font-size="17" font-weight="600">'
        "Out-of-sample detection: micro F1, 95% call-level bootstrap CI</text>",
        '<text class="mute" x="24" y="56" font-size="12.5">Each policy scored on a template pack written '
        "after it by an agent that never saw any policy; 20 000 calls per pack, seed 20261206.</text>",
    ]
    axis_bottom = top + row * len(SCORES) - 8
    for tick in range(0, 101, 25):
        x = left + span * tick / 100
        out.append(
            f'<line class="grid" x1="{x}" y1="{top - 6}" x2="{x}" y2="{axis_bottom}" stroke-width="1"/>'
        )
        out.append(
            f'<text class="mute" x="{x}" y="{axis_bottom + 16}" font-size="11" text-anchor="middle">'
            f"{tick}%</text>"
        )
    for i, (label, file, pack) in enumerate(SCORES):
        s = micro(file, pack)
        y = top + i * row
        colour = "#4f46e5" if i == 0 else "#8b95a7"
        bar = span * s["f1"]
        x_lo, x_hi = left + span * s["lo"], left + span * s["hi"]
        weight = "700" if i == 0 else "500"
        whisker = 'stroke="#f59e0b" stroke-width="2"'
        out += [
            f'<text class="fg" x="24" y="{y + 13}" font-size="13.5" font-weight="{weight}">'
            f"{escape(label)}</text>",
            f'<text class="mute" x="24" y="{y + 30}" font-size="11.5">'
            f"precision {pct(s['p'])}%, recall {pct(s['r'])}%</text>",
            f'<rect x="{left}" y="{y}" width="{bar:.1f}" height="20" rx="4" fill="{colour}"/>',
            f'<line x1="{x_lo:.1f}" y1="{y + 10}" x2="{x_hi:.1f}" y2="{y + 10}" {whisker}/>',
            f'<line x1="{x_lo:.1f}" y1="{y + 4}" x2="{x_lo:.1f}" y2="{y + 16}" {whisker}/>',
            f'<line x1="{x_hi:.1f}" y1="{y + 4}" x2="{x_hi:.1f}" y2="{y + 16}" {whisker}/>',
            f'<text class="fg" x="{left + span + 14}" y="{y + 15}" font-size="13.5" font-weight="{weight}">'
            f"{pct(s['f1'])}% [{pct(s['lo'])}, {pct(s['hi'])}]</text>",
        ]
    out.append(
        f'<text class="mute" x="24" y="{height - 16}" font-size="11">Development sets (dev, held-out) score '
        "100% under v4 and are not shown: they are not evidence. Source: docs/bench/eval-*.json, "
        "table in docs/EVAL.md.</text>"
    )
    out.append("</svg>")
    return "\n".join(out) + "\n"


# ---- animated terminal ------------------------------------------------------------------------------
CYCLE = 20.0  # seconds per loop
CHAR_W, LINE_H, PAD, BAR = 7.85, 18, 18, 34


def demo_lines() -> list[tuple[str, str, float]]:
    """(css class, text, seconds before the line appears). Log lines are checked against the file."""
    log = [line for line in RUN_LOG.read_text(encoding="utf-8").splitlines() if not line.startswith("# ")]

    def take(start: str, count: int) -> list[str]:
        i = next(n for n, line in enumerate(log) if line.startswith(start))
        return log[i : i + count]

    lines: list[tuple[str, str, float]] = [
        ("dim", "# docker build: pinned base images, uv sync --frozen (build output omitted)", 0.6),
    ]
    head = take("YuGuard end-to-end run", 8)
    gaps = (0.5, 0.6, 0.5, 0.4, 1.4, 0.3, 0.3, 0.4)
    lines += [
        ("hl" if n == 0 else "pack" if t.startswith("pack ") else "out", t, g)
        for n, (t, g) in enumerate(zip(head, gaps, strict=True))
    ]
    lines.append(("dim", "  ... packs blind and dev: the same stages ...", 0.6))
    table = take("[blind2]", 10)
    lines += [
        ("ok" if n == 0 else "all" if t.startswith("  ALL") else "head" if n == 1 else "out", t, 0.12)
        for n, t in enumerate(table)
    ]
    lines += [("out", take("  classifier alone (17862 turns)", 1)[0], 0.2)]
    lines.append(("dim", "  ... [blind] and [dev] tables omitted ...", 0.5))
    lines += [("out", take("total 43.6 s", 1)[0], 0.5), ("ok", take("make run: total", 1)[0], 0.5)]
    for _, text, _ in lines:
        assert text.startswith(("# docker build", "  ...")) or text in log, text  # noqa: S101
    return lines


def demo_svg() -> str:
    lines = demo_lines()
    command = "$ make run"
    longest = max(len(t) for _, t, _ in lines)
    width = round(PAD * 2 + CHAR_W * longest + 10)
    height = BAR + PAD + LINE_H * (len(lines) + 1) + 12
    keyframes: list[str] = []
    body: list[str] = []

    def appear(name: str, t: float) -> None:
        p = 100 * t / CYCLE
        keyframes.append(
            f"@keyframes {name} {{ 0%, {p:.2f}% {{ opacity: 0 }} {p + 0.4:.2f}%, 93% {{ opacity: 1 }} "
            f"97%, 100% {{ opacity: 0 }} }} .{name} {{ animation: {name} {CYCLE}s linear infinite; }}"
        )

    t = 0.5
    y0 = BAR + PAD + 4
    tspans = []
    for i, ch in enumerate(command):
        t += 0.09
        appear(f"c{i}", t)
        cls = "prompt" if ch == "$" else "cmd"
        tspans.append(f'<tspan class="{cls} c{i}">{escape(ch)}</tspan>')
    body.append(f'<text class="shown" x="{PAD}" y="{y0}" xml:space="preserve">{"".join(tspans)}</text>')
    t += 0.4
    for n, (cls, text, gap) in enumerate(lines, start=1):
        t += gap
        appear(f"l{n}", t)
        body.append(
            f'<text class="{cls} l{n}" x="{PAD}" y="{y0 + n * LINE_H}" xml:space="preserve">'
            f"{escape(text)}</text>"
        )
    assert t < 0.9 * CYCLE, t  # noqa: S101 - everything is on screen before the fade-out
    style = """
  text { font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, 'Liberation Mono', monospace;
         font-size: 13px; fill: #c9d1d9; opacity: 0; }
  .title { font-family: -apple-system, 'Segoe UI', Helvetica, Arial, sans-serif; fill: #9198a1; opacity: 1; }
  .prompt { fill: #3fb950; } .cmd { fill: #e6edf3; font-weight: 600; }
  .dim { fill: #6e7681; font-style: italic; }
  .hl { fill: #58a6ff; font-weight: 600; } .pack { fill: #79c0ff; } .ok { fill: #3fb950; font-weight: 600; }
  .head { fill: #8b949e; } .all { fill: #e3b341; font-weight: 700; } .shown { opacity: 1; }
"""
    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" role="img" aria-labelledby="t">',
        '<title id="t">Animated replay of a real cold make run (abridged): build, simulate, audit, '
        "verify, evaluate</title>",
        "<style>" + style + "\n".join(keyframes) + "</style>",
        f'<rect width="{width}" height="{height}" rx="10" fill="#0d1117"/>',
        f'<rect width="{width}" height="{BAR}" rx="10" fill="#161b22"/>',
        f'<rect y="{BAR - 10}" width="{width}" height="10" fill="#161b22"/>',
        '<circle cx="20" cy="17" r="6" fill="#ff5f56"/><circle cx="40" cy="17" r="6" fill="#ffbd2e"/>'
        '<circle cx="60" cy="17" r="6" fill="#27c93f"/>',
        f'<text class="title" x="{width / 2}" y="22" font-size="12" text-anchor="middle">'
        "yuguard: make run (real output, reduced sample, abridged)</text>",
        *body,
        "</svg>",
    ]
    return "\n".join(out) + "\n"


def main() -> None:
    ASSETS.mkdir(parents=True, exist_ok=True)
    (ASSETS / "scores.svg").write_text(scores_svg(), encoding="utf-8", newline="\n")
    (ASSETS / "demo.svg").write_text(demo_svg(), encoding="utf-8", newline="\n")
    print("wrote", ASSETS / "scores.svg", "and", ASSETS / "demo.svg")


if __name__ == "__main__":
    main()
