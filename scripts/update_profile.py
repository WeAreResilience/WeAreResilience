#!/usr/bin/env python3
"""Rebuild the profile README tables and SVG graphics from live GitHub data.

Requires: Python 3.9+ (stdlib only) and the `gh` CLI (authenticated or GH_TOKEN set).
Reads merged and open pull requests the account has sent to repositories it does not own,
then rewrites the content between <!-- AUTO:name:start --> and <!-- AUTO:name:end -->
markers in README.md, and the SVG files in assets/. A file is only written when its
content changed, so a no-change run leaves the working tree clean.

Run from the repository root:  python3 scripts/update_profile.py
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import math
import random
import re
import subprocess
import sys
from collections import defaultdict
from pathlib import Path
from xml.sax.saxutils import escape
from zoneinfo import ZoneInfo

AUTHOR = "WeAreResilience"
TZ = ZoneInfo("America/Chicago")
ROOT = Path(__file__).resolve().parent.parent
README = ROOT / "README.md"
ASSETS = ROOT / "assets"
WRITEUPS = ROOT / "writeups"
SNAPSHOT = ROOT / "data" / "merged-snapshot.json"

# Display names and the fixed ordering for home organizations. Anything not listed here
# is shown under its GitHub owner name and sorted alphabetically after these.
ORG_NAMES = {
    "nvidia": "NVIDIA",
    "anthropics": "Anthropic",
    "meta": "Meta",
    "microsoft": "Microsoft",
    "awslabs": "AWS Labs",
    "cloudflare": "Cloudflare",
    "paradigmxyz": "Paradigm",
    "chainsafe": "ChainSafe",
    "supabase": "Supabase",
}
HOME_ORDER = ["nvidia", "anthropics", "meta", "microsoft", "awslabs", "cloudflare"]

# Case-study cards: (repo, pull number, org label, project label, title lines, body lines)
# Tech stack rows. Languages are derived from each merged repo's primary language (GitHub API).
STACK_STATIC = [
    ("AI, GPU and quantum", "CUDA-Q Pulse, NeMo Agent Toolkit, cuDF, GPU Operator, Model Context Protocol (MCP)"),
    ("Web, data and payments", "Next.js, React, Supabase/PostgreSQL, Stripe, Vercel, Cloudflare Workers (client work, private repositories)"),
    ("Testing and delivery", "pytest, Vitest, Jest, Playwright, GitHub Actions, Docker, Kubernetes operators"),
]

# Palettes. Brand teal is taken from the current banner (network-graph nodes and rule line).
THEMES = {
    # Colours sampled from the banner: node teal about (99,198,211), line teal about (15,46,51) on near-black (4,4,4).
    "light": dict(bg="#f3f9fa", panel="#ffffff", border="#c9dde1", text="#17262b", muted="#566c73", body="#33484f",
                  accent="#0a7f90", accent2="#12a5b8", bar_top="#12a5b8", bar_bot="#0a7f90", dim="#d5e6e9", node="#1596a8"),
    "dark": dict(bg="#0a1618", panel="#060c0d", border="#173339", text="#e8f1f3", muted="#8fa8ae", body="#b9cdd2",
                 accent="#63c6d3", accent2="#3aa4b4", bar_top="#63c6d3", bar_bot="#1d7f8d", dim="#13282c", node="#63c6d3"),
}
FONT = "Inter, 'Segoe UI', -apple-system, 'Helvetica Neue', Arial, sans-serif"
changed_files: list[str] = []


# ---------------------------------------------------------------- data

def gh_json(args: list[str]):
    out = subprocess.run(["gh", *args], check=True, capture_output=True, text=True).stdout
    return json.loads(out)


def fetch_prs(state_flag: list[str]) -> list[dict]:
    rows = gh_json(["search", "prs", "--author", AUTHOR, *state_flag, "--limit", "1000",
                    "--json", "repository,number,closedAt,url,isDraft"])
    result = []
    for r in rows:
        name = r["repository"]["nameWithOwner"]
        owner = name.split("/")[0]
        if owner.lower() == AUTHOR.lower():
            continue  # only contributions to projects owned by others
        result.append(dict(repo=name, owner=owner, project=name.split("/")[1], number=r["number"],
                           url=r["url"], closed=r.get("closedAt"), draft=r.get("isDraft", False)))
    return result


def org_name(owner: str) -> str:
    return ORG_NAMES.get(owner.lower(), owner)


def org_rank(owner: str):
    o = owner.lower()
    if o in HOME_ORDER:
        return (0, HOME_ORDER.index(o), "")
    return (1, 0, org_name(owner).lower())


def group_by_project(prs: list[dict]) -> list[tuple[str, str, list[dict]]]:
    groups: dict[str, list[dict]] = defaultdict(list)
    for p in prs:
        groups[p["repo"]].append(p)
    ordered = sorted(groups.items(), key=lambda kv: (org_rank(kv[0].split("/")[0]), kv[0].split("/")[1].lower()))
    return [(repo, org_name(repo.split("/")[0]), sorted(v, key=lambda x: x["number"])) for repo, v in ordered]


def local_dt(iso: str) -> dt.datetime:
    return dt.datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(TZ)


# ---------------------------------------------------------------- file helpers

def write_if_changed(path: Path, content: str) -> bool:
    old = path.read_text() if path.exists() else None
    if old == content:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)
    changed_files.append(str(path.relative_to(ROOT)))
    return True


BLOCKS = ("in-review-line", "merged-table", "review-table", "stack", "writeup-index", "writeup-details")


def block_pat(name: str) -> re.Pattern:
    return re.compile(rf"(<!-- AUTO:{name}:start -->).*?(<!-- AUTO:{name}:end -->)", re.S)


def replace_block(text: str, name: str, body: str) -> str:
    return block_pat(name).sub(lambda m: m.group(1) + "\n" + body + "\n" + m.group(2), text)


# The legacy list sync (oss/update_readme_prs.sh) rewrites everything from "### Merged" up to
# "Client work lives" and drops the merged-table and review-table markers. Put the designed
# section back, with empty marker blocks, so the update below can refill it.
LISTS_SECTION = re.compile(r"^### Merged\n.*?(?=^Client work lives)", re.S | re.M)
LISTS_TEMPLATE = (
    "### Merged\n\n"
    "<!-- AUTO:merged-table:start -->\n<!-- AUTO:merged-table:end -->\n\n"
    '"Shipped in" is the first published release of the project that includes the merge. '
    "A blank cell means no published release includes it yet.\n\n"
    "### In review\n\n"
    "<!-- AUTO:review-table:start -->\n<!-- AUTO:review-table:end -->\n\n"
)


def restore_missing_blocks(text: str, live_ok: bool) -> tuple[str, list[str]]:
    missing = [n for n in BLOCKS if not block_pat(n).search(text)]
    # Only when live status is known, so the review panel can be refilled right away.
    if live_ok and set(missing) & {"merged-table", "review-table"} and LISTS_SECTION.search(text):
        text = LISTS_SECTION.sub(lambda m: LISTS_TEMPLATE, text, count=1)
        print("restored marker blocks in the Merged / In review section")
    return text, [n for n in BLOCKS if not block_pat(n).search(text)]


def phone_sources(base: str) -> str:
    """Phone-width variants come first, so on narrow screens they win over the desktop sources."""
    return (f'  <source media="(max-width: 600px) and (prefers-color-scheme: dark)" srcset="assets/{base}-phone-dark.svg">\n'
            f'  <source media="(max-width: 600px)" srcset="assets/{base}-phone-light.svg">\n')


def picture(base: str, alt: str, extra: str = "") -> str:
    return (f'<picture>\n{phone_sources(base)}  <source media="(prefers-color-scheme: dark)" srcset="assets/{base}-dark.svg">\n'
            f'  <img src="assets/{base}-light.svg" alt="{escape(alt, {chr(34): "&quot;"})}"{extra}>\n</picture>')


# ---------------------------------------------------------------- SVG builders

def svg_open(w: int, h: int, label: str, t: dict) -> str:
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" '
            f'role="img" aria-label="{escape(label, {chr(34): "&quot;"})}" font-family="{FONT}">\n<title>{escape(label)}</title>\n')


def panel(w: int, h: int, t: dict, rx: int = 12) -> str:
    return (f'<rect x="0.5" y="0.5" width="{w-1}" height="{h-1}" rx="{rx}" fill="{t["panel"]}" stroke="{t["border"]}"/>\n')


# ---------------------------------------------------------------- network-style SVG builders
# One visual language everywhere (same as the banner): small teal nodes joined by thin lines.
# Every motif is generated from its own seed (a hash of its name), so each one is different but the
# output is identical on every run: no churn commits. Only rng.random() is used, which is stable
# across Python versions, and all coordinates are snapped to half pixels.
NODE_R = 2.6      # standard node radius
HALO_R = 7.5      # default soft glow around a highlighted node
STROKE = 1.0      # standard line width


def rng_for(name: str) -> random.Random:
    return random.Random(int.from_bytes(hashlib.sha256(name.encode()).digest()[:8], "big"))


def rr(rng: random.Random, a: float, b: float) -> float:
    return a + (b - a) * rng.random()


def pick(rng: random.Random, n: int) -> int:
    return min(n - 1, int(rng.random() * n))


def q(v: float) -> float:
    return round(v * 2) / 2


def clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def esc_attr(text: str) -> str:
    return escape(text, {'"': "&quot;"})


def halo_def(t: dict, hid: str = "halo") -> str:
    return (f'<radialGradient id="{hid}"><stop offset="0" stop-color="{t["node"]}" stop-opacity="0.50"/>'
            f'<stop offset="0.45" stop-color="{t["node"]}" stop-opacity="0.16"/>'
            f'<stop offset="1" stop-color="{t["node"]}" stop-opacity="0"/></radialGradient>')


def net_node(x: float, y: float, t: dict, r: float = NODE_R, glow: bool = False, hid: str = "halo",
             hr: float = HALO_R) -> str:
    out = f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{hr:.1f}" fill="url(#{hid})"/>' if glow else ""
    return out + f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{r:.1f}" fill="{t["node"]}"/>\n'


def net_line(x1: float, y1: float, x2: float, y2: float, t: dict, op: float = 0.4, w: float = STROKE) -> str:
    return (f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" stroke="{t["node"]}" '
            f'stroke-width="{w}" stroke-opacity="{op:.2f}" stroke-linecap="round"/>\n')


def smooth_path(pts: list[tuple[float, float]], k: float, ylim: tuple[float, float]) -> str:
    """Catmull-Rom curve through pts as an SVG path. k=0 is straight segments, k=1 is fully rounded."""
    d = f"M{pts[0][0]:.1f},{pts[0][1]:.1f}"
    for i in range(len(pts) - 1):
        p0 = pts[i - 1] if i > 0 else pts[i]
        p1, p2 = pts[i], pts[i + 1]
        p3 = pts[i + 2] if i + 2 < len(pts) else pts[i + 1]
        c1 = (p1[0] + (p2[0] - p0[0]) / 6 * k, clamp(p1[1] + (p2[1] - p0[1]) / 6 * k, *ylim))
        c2 = (p2[0] - (p3[0] - p1[0]) / 6 * k, clamp(p2[1] - (p3[1] - p1[1]) / 6 * k, *ylim))
        d += f" C{c1[0]:.1f},{c1[1]:.1f} {c2[0]:.1f},{c2[1]:.1f} {p2[0]:.1f},{p2[1]:.1f}"
    return d


# ---- stat cards

def _stat_cards(merged: list[dict], opened: list[dict], shipped: dict) -> list[tuple]:
    orgs = sorted({p["owner"] for p in merged}, key=org_rank)
    n_rel = sum(1 for p in merged if (shipped.get(f"{p['repo']}#{p['number']}") or {}).get("release"))
    lead = ", ".join(org_name(o) for o in orgs[:3])
    more = len(orgs) - 3
    cards = [
        ("MERGED PULL REQUESTS", str(len(merged)), "", "Into projects owned by others"),
        ("ORGANIZATIONS", str(len(orgs)), "", f"{lead} and {more} more" if more > 0 else lead),
        ("IN REVIEW", str(len(opened)), "", "Open and not yet merged"),
        ("IN A PUBLISHED RELEASE", str(n_rel), f"of {len(merged)}", "Verified against release tags"),
    ]
    return cards


def stat_cards_svg(merged: list[dict], opened: list[dict], shipped: dict, t: dict) -> str:
    """One row of four dashboard cards: merged, organizations, in review, shipped in a published release."""
    cards = _stat_cards(merged, opened, shipped)
    W, H, gap = 1200, 148, 20
    cw = (W - gap * 3) / 4
    s = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" role="img" '
         f'aria-label="{esc_attr("Open-source summary: " + "; ".join(f"{c[1]} {c[0].lower()}" for c in cards))}" font-family="{FONT}">\n')
    s += f'<title>{escape("Open-source summary")}</title>\n<defs>{halo_def(t)}'
    s += '</defs>\n'
    for i, (label, num, suffix, note) in enumerate(cards):
        x = i * (cw + gap)
        s += f'<rect x="{x + 0.5:.1f}" y="0.5" width="{cw - 1:.1f}" height="{H - 1}" rx="12" fill="{t["panel"]}" stroke="{t["border"]}"/>\n'
        s += glass_fill(f"gs{i}", x, 0, cw, H, 12, t, f"stat-{i}")
        s += (f'<text x="{x + 24:.1f}" y="40" font-size="13" font-weight="600" letter-spacing="2" fill="{t["muted"]}">{label}</text>\n')
        s += (f'<text x="{x + 24:.1f}" y="94" font-size="54" font-weight="700" letter-spacing="-1.5" fill="{t["text"]}">{num}'
              + (f'<tspan dx="10" font-size="18" font-weight="400" letter-spacing="0" fill="{t["muted"]}">{suffix}</tspan>' if suffix else "")
              + '</text>\n')
        s += f'<text x="{x + 24:.1f}" y="124" font-size="14" fill="{t["muted"]}">{escape(note)}</text>\n'
    s += "</svg>\n"
    return s


# ---- merged by organization (horizontal bars)

def _org_rows(merged: list[dict]) -> list[tuple[str, int]]:
    counts: dict[str, int] = defaultdict(int)
    for p in merged:
        counts[p["owner"]] += 1
    others = sorted([o for o in counts if o.lower() != "nvidia"], key=lambda o: (-counts[o], org_name(o).lower()))
    rows: list[tuple[str, int]] = [(org_name(o), counts[o]) for o in counts if o.lower() == "nvidia"]
    rows += [(org_name(o), counts[o]) for o in others]
    return rows


def org_bars_svg(merged: list[dict], opened: list[dict], t: dict) -> str:
    """Minimal horizontal bar chart of merged pull requests by organization, in the stat-card style. No dots or nodes."""
    rows = _org_rows(merged)

    W, row_h = 1200, 54
    head, bot = 114, 14
    H = head + row_h * len(rows) + bot
    lx0, lx1 = 228.0, W - 80.0
    vmax = max(c for _, c in rows) or 1
    s = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" role="img" '
         f'aria-label="{esc_attr("Merged pull requests by organization: " + "; ".join(f"{n} {c}" for n, c in rows))}" font-family="{FONT}">\n')
    s += '<title>Merged pull requests by organization</title>\n'
    s += (f'<defs><linearGradient id="bar" x1="0" x2="1" y1="0" y2="0"><stop offset="0" stop-color="{t["bar_bot"]}"/>'
          f'<stop offset="1" stop-color="{t["bar_top"]}"/></linearGradient>'
          '</defs>\n')
    s += f'<rect x="0.5" y="0.5" width="{W - 1}" height="{H - 1}" rx="12" fill="{t["panel"]}" stroke="{t["border"]}"/>\n'
    s += glass_fill("gb", 0, 0, W, H, 12, t, "bars")
    s += f'<text x="24" y="50" font-size="13" font-weight="600" letter-spacing="2" fill="{t["muted"]}">MERGED BY ORGANIZATION</text>\n'
    if opened:
        s += f'<text x="{W - 24}" y="50" font-size="14" text-anchor="end" fill="{t["muted"]}">{len(opened)} in review</text>\n'
    s += f'<text x="24" y="86" font-size="22" font-weight="600" letter-spacing="-0.2" fill="{t["text"]}">Upstream pull requests merged</text>\n'
    s += f'<line x1="24" y1="104" x2="{W - 24}" y2="104" stroke="{t["border"]}" stroke-opacity="0.8"/>\n'
    for i, (name, c) in enumerate(rows):
        cy = head + row_h * i + row_h / 2
        bw = q((lx1 - lx0) * c / vmax)
        s += (f'<text x="24" y="{cy + 6:.1f}" font-size="18" font-weight="500" fill="{t["text"]}">{escape(name)}</text>\n')
        s += f'<rect x="{lx0}" y="{cy - 8:.1f}" width="{max(bw, 16):.1f}" height="16" rx="8" fill="url(#bar)"/>\n'
        s += f'<text x="{lx0 + bw + 18:.1f}" y="{cy + 7:.1f}" font-size="19" font-weight="600" fill="{t["text"]}">{c}</text>\n'
    s += "</svg>\n"
    return s


# ---- obsidian glass finish
# Shared finish for every panel: faint crystal facets, a soft inner vignette and a hairline specular edge.
# Seeded per panel, so each one has its own facet pattern and the output never changes between runs.

def is_dark(t: dict) -> bool:
    return t["panel"] == "#060c0d"


def glass_fill(pid: str, x: float, y: float, w: float, h: float, rx: float, t: dict, seed: str,
               edge: bool = True, clip: bool = True) -> str:
    rng = rng_for(f"glass-{seed}")
    dark = is_dark(t)
    cols, rows = max(3, int(w / 190)), max(2, int(h / 70))
    gx = [[x + w * i / cols + (rr(rng, -0.28, 0.28) * w / cols if 0 < i < cols else 0) for i in range(cols + 1)] for _ in range(rows + 1)]
    gy = [[y + h * j / rows + (rr(rng, -0.28, 0.28) * h / rows if 0 < j < rows else 0) for _ in range(cols + 1)] for j in range(rows + 1)]
    tints = [("#ffffff", 0.035), ("#63c6d3", 0.05)] if dark else [("#0a7f90", 0.05), ("#17262b", 0.03)]
    s = ""
    if clip:
        s += f'<clipPath id="{pid}c"><rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" rx="{rx}"/></clipPath><g clip-path="url(#{pid}c)">\n'
    for j in range(rows):
        for i in range(cols):
            a, b = (gx[j][i], gy[j][i]), (gx[j][i + 1], gy[j][i + 1])
            c, d = (gx[j + 1][i + 1], gy[j + 1][i + 1]), (gx[j + 1][i], gy[j + 1][i])
            tris = [(a, b, c), (a, c, d)] if rng.random() < 0.5 else [(a, b, d), (b, c, d)]
            for tri in tris:
                col, mx = tints[pick(rng, 2)]
                pts = " ".join(f"{px:.1f},{py:.1f}" for px, py in tri)
                s += (f'<polygon points="{pts}" fill="{col}" fill-opacity="{rr(rng, 0.004, mx):.3f}" '
                      f'stroke="{col}" stroke-opacity="{0.05 if dark else 0.07}" stroke-width="0.6"/>\n')
    vig = "#000000" if dark else "#0a3a42"
    s += (f'<radialGradient id="{pid}v" cx="0.5" cy="0.45" r="0.78"><stop offset="0.5" stop-color="{vig}" stop-opacity="0"/>'
          f'<stop offset="1" stop-color="{vig}" stop-opacity="{0.38 if dark else 0.07}"/></radialGradient>'
          f'<rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" fill="url(#{pid}v)"/>\n')
    if clip:
        s += "</g>\n"
    if edge:
        s += glass_edge(pid, x, y, w, h, rx, t)
    return s


def glass_edge(pid: str, x: float, y: float, w: float, h: float, rx: float, t: dict) -> str:
    dark = is_dark(t)
    col = "#ffffff" if dark else t["accent2"]
    return (f'<linearGradient id="{pid}s" gradientUnits="userSpaceOnUse" x1="{x:.1f}" y1="{y:.1f}" x2="{x + w * 0.7:.1f}" y2="{y + h:.1f}">'
            f'<stop offset="0" stop-color="{col}" stop-opacity="{0.45 if dark else 0.6}"/>'
            f'<stop offset="0.35" stop-color="{col}" stop-opacity="{0.10 if dark else 0.18}"/>'
            f'<stop offset="1" stop-color="{col}" stop-opacity="0"/></linearGradient>'
            f'<rect x="{x + 0.6:.1f}" y="{y + 0.6:.1f}" width="{w - 1.2:.1f}" height="{h - 1.2:.1f}" rx="{rx}" fill="none" '
            f'stroke="url(#{pid}s)" stroke-width="1.2"/>\n')


def svg_head(w: int, h: int, title: str, desc: str, t: dict, vb_h: int | None = None) -> str:
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{vb_h or h}" viewBox="0 0 {w} {vb_h or h}" role="img" '
            f'aria-labelledby="t d" font-family="{FONT}">\n<title id="t">{escape(title)}</title>\n<desc id="d">{escape(desc)}</desc>\n')


# ---- write-up index: one linked obsidian row per write-up

# (repo, PR, write-up file, organisation, project, one-line problem). Release status comes from live data.
WRITEUP_INDEX = [
    ("NVIDIA/cudaq-pulse", 152, "cudaq-pulse-152", "NVIDIA", "cudaq-pulse", "Calibration helpers had no known-value tests."),
    ("NVIDIA/NeMo-Agent-Toolkit", 2428, "nemo-agent-toolkit-2428", "NVIDIA", "NeMo Agent Toolkit", "Model errors did not name the rejected model."),
    ("NVIDIA/NeMo-Agent-Toolkit", 2519, "nemo-agent-toolkit-2519", "NVIDIA", "NeMo Agent Toolkit", "Truncated model output was parsed as complete."),
    ("anthropics/buffa", 713, "buffa-713", "Anthropic", "buffa", "Documentation gaps and an unclear error message."),
    ("meta/astryx", 7528, "astryx-7528", "Meta", "astryx", "Long content overflowed its grid cell."),
    ("awslabs/ferret-scan", 760, "ferret-scan-760", "AWS Labs", "ferret-scan", "Unquoted URL secrets captured the wrong value."),
    ("agent-of-empires/agent-of-empires", 4477, "agent-of-empires-4477", "agent-of-empires", "agent-of-empires", "Long notice timeouts made notices vanish."),
    ("ChainSafe/lodestar", 10383, "lodestar-10383", "ChainSafe", "lodestar", "Attester duties returned 400 before genesis."),
    ("paradigmxyz/reth", 27899, "reth-27899", "Paradigm", "reth", "A JWT secret was loaded with the auth server off."),
    ("NVIDIA/cudaq-pulse", 792, "cudaq-pulse-792", "NVIDIA", "cudaq-pulse", "An invalid Controller clock was accepted."),
    ("NVIDIA/nodewright", 1127, "nodewright-1127", "NVIDIA", "nodewright", "make run ignored AGENT_IMAGE without saying so."),
    ("NVIDIA/cudf", 25635, "cudf-25635", "NVIDIA", "cudf", "pylibcudf bit_cast copied where libcudf returns a view."),
]


def row_motif(slug: str, x0: float, y0: float, w: float, h: float, t: dict) -> str:
    """A small seeded constellation for a row corner. Each row gets a different count, spread and highlight."""
    rng = rng_for(f"rowmotif-{slug}")
    n = 4 + pick(rng, 4)
    pts = sorted([(q(x0 + rr(rng, 0, w)), q(y0 + rr(rng, 0, h))) for _ in range(n)])
    out = ""
    for i in range(n - 1):
        out += net_line(pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1], t, round(rr(rng, 0.3, 0.5), 2))
    for _ in range(pick(rng, 3)):
        a, b = pick(rng, n), pick(rng, n)
        if a != b:
            out += net_line(pts[a][0], pts[a][1], pts[b][0], pts[b][1], t, 0.22)
    bright = pick(rng, n)
    for i, (px, py) in enumerate(pts):
        out += net_node(px, py, t, r=round(rr(rng, 1.6, 2.6) + (0.9 if i == bright else 0), 1), glow=(i == bright),
                        hid=f"rh", hr=round(rr(rng, 7, 10), 1))
    return out


def writeup_row_svg(row: tuple, status: str | None, t: dict) -> str:
    repo, pr, slug, org, project, line = row
    W, H, PAD = 1200, 84, 8
    s = svg_head(W, H, f"Write-up: {project} pull request #{pr}",
                 f"{org} {project}, pull request {pr}. {line} " + (f"Shipped in {status}." if status else "Not yet in a published release."),
                 t, vb_h=H + PAD)
    s += f'<defs>{halo_def(t, "rh")}</defs>\n'
    s += f'<rect x="0.5" y="0.5" width="{W - 1}" height="{H - 1}" rx="14" fill="{t["panel"]}" stroke="{t["border"]}"/>\n'
    s += glass_fill("gr", 0, 0, W, H, 14, t, f"row-{slug}")
    s += f'<text x="32" y="34" font-size="12" font-weight="600" letter-spacing="2" fill="{t["muted"]}">{escape(org.upper())}</text>\n'
    s += f'<text x="32" y="62" font-size="22" font-weight="600" fill="{t["text"]}">{escape(project)}</text>\n'
    s += f'<text x="330" y="38" font-size="17" fill="{t["text"]}">{escape(line)}</text>\n'
    s += f'<text x="330" y="64" font-size="14" fill="{t["muted"]}">Pull request #{pr}</text>\n'
    s += f'<text x="780" y="34" font-size="12" font-weight="600" letter-spacing="2" fill="{t["muted"]}">SHIPPED IN</text>\n'
    if status:
        s += f'<text x="780" y="62" font-size="19" font-weight="600" fill="{t["accent"]}">{escape(status)}</text>\n'
    else:
        s += f'<text x="780" y="62" font-size="16" fill="{t["muted"]}">Not yet in a release</text>\n'
    s += row_motif(slug, 1040, 12, 128, 34, t)
    s += f'<text x="{W - 32}" y="66" font-size="14" font-weight="600" text-anchor="end" fill="{t["accent"]}">Case study  \u2192</text>\n'
    s += "</svg>\n"
    return s


def writeup_index_md(merged: list[dict]) -> str:
    have = {(p["repo"].lower(), p["number"]) for p in merged}
    lines = ["<p>"]
    for repo, pr, slug, org, project, line in WRITEUP_INDEX:
        if (repo.lower(), pr) not in have or not (WRITEUPS / f"{slug}.md").exists():
            continue
        lines.append(f'<a href="writeups/{slug}.md"><picture>\n{phone_sources(f"writeup-{slug}")}  <source media="(prefers-color-scheme: dark)" srcset="assets/writeup-{slug}-dark.svg">\n'
                     f'  <img src="assets/writeup-{slug}-light.svg" alt="{esc_attr(f"{project} pull request #{pr}: {line}")}" width="100%">\n</picture></a>')
    lines.append("</p>")
    return "\n".join(lines)


# ---- how I work: four-step flow

FLOW_STEPS = [
    ("01", ["Understand", "the issue"], "Read the issue, the contributing guide and the project's conventions before changing anything.", "scope"),
    ("02", ["Scoped fix"], "One issue, one pull request. The smallest change that fixes the problem and matches how the project writes code.", "bracket"),
    ("03", ["Tests and mutation", "checks"], "The new test fails on the old code and passes on the fix. Each covered branch is broken in turn to confirm a test catches it.", "check"),
    ("04", ["Evidence in the", "pull request"], "The description says what was wrong, what changed and exactly how it was tested, so a maintainer can review it quickly.", "doc"),
]
FLOW_ICONS = {
    "scope": '<circle cx="10.5" cy="10.5" r="6.5"/><path d="M15.5 15.5L21 21"/>',
    "bracket": '<path d="M3 8V3h5M16 3h5v5M21 16v5h-5M8 21H3v-5"/><circle cx="12" cy="12" r="2.2"/>',
    "check": '<rect x="3.5" y="3.5" width="17" height="17" rx="3.5"/><path d="M8 12.5l3 3 5-6"/>',
    "doc": '<path d="M6 3h8l4 4v14H6z"/><path d="M9 12h6M9 16h6"/>',
}


def flow_svg(t: dict) -> str:
    import textwrap
    W, H = 1200, 300
    cw = W / 4
    summary = " ".join(f"{n}. {' '.join(tl)}: {body}" for n, tl, body, _ in FLOW_STEPS)
    s = svg_head(W, H, "How I work: four steps", summary, t)
    s += f'<rect x="0.5" y="0.5" width="{W - 1}" height="{H - 1}" rx="14" fill="{t["panel"]}" stroke="{t["border"]}"/>\n'
    s += glass_fill("gf", 0, 0, W, H, 14, t, "flow")
    for i, (num, title, body, icon) in enumerate(FLOW_STEPS):
        x = i * cw
        if i:
            s += f'<line x1="{x:.1f}" y1="28" x2="{x:.1f}" y2="{H - 28}" stroke="{t["border"]}"/>\n'
            s += (f'<path d="M{x - 3:.1f},43 L{x + 3:.1f},48 L{x - 3:.1f},53" fill="none" stroke="{t["accent"]}" stroke-width="1.5" '
                  f'stroke-linecap="round" stroke-linejoin="round" stroke-opacity="0.9"/>\n')
        s += f'<text x="{x + 36:.1f}" y="56" font-size="14" font-weight="600" letter-spacing="2.4" fill="{t["accent"]}">{num}</text>\n'
        s += (f'<g transform="translate({x + cw - 36 - 24:.1f},36)" fill="none" stroke="{t["accent"]}" stroke-width="1.5" '
              f'stroke-linecap="round" stroke-linejoin="round" stroke-opacity="0.85">{FLOW_ICONS[icon]}</g>\n')
        for k, tl in enumerate(title):
            s += f'<text x="{x + 36:.1f}" y="{108 + 26 * k}" font-size="20" font-weight="600" fill="{t["text"]}">{escape(tl)}</text>\n'
        for k, ln in enumerate(textwrap.wrap(body, 30)):
            s += f'<text x="{x + 36:.1f}" y="{172 + 24 * k}" font-size="14.5" fill="{t["muted"]}">{escape(ln)}</text>\n'
    s += "</svg>\n"
    return s


# ---- dividers

# ---- section banners
# A slim dark panel that echoes the main banner: spaced capitals, a thin rule and a seeded node network.
BANNER_SPECS = [  # (file, index, title, descriptor)
    ("open-source", "01", "OPEN SOURCE", "Upstream contributions"),
    ("case-studies", "02", "CASE STUDIES", "Problem, fix and evidence"),
    ("how-i-work", "03", "HOW I WORK", "Method"),
    ("tech-stack", "04", "TECH STACK", "Languages and tools"),
    ("clients", "05", "CLIENT WORK", "Remote and asynchronous"),
    ("contact", "06", "CONTACT", "Contracts and collaboration"),
]
BANNER_BORDER = {"light": "#1a3a41", "dark": "#1d4048"}


def banner_svg(t: dict, tn: str, name: str, index: str, title: str, sub: str) -> str:
    rng = rng_for(f"banner-{name}")
    W, H = 1200, 96
    node = "#63c6d3"
    x0 = rr(rng, 560, 700)
    cols, rows = 9 + pick(rng, 5), 3
    pts: list[tuple[float, float]] = []
    for c in range(cols):
        for r in range(rows):
            if rng.random() < 0.22:
                continue
            x = x0 + (W - 20 - x0) * (c + 0.5) / cols + rr(rng, -0.38, 0.38) * (W - x0) / cols
            y = 14 + (H - 28) * (r + 0.5) / rows + rr(rng, -10, 10)
            pts.append((q(clamp(x, x0, W - 12)), q(clamp(y, 10, H - 10))))
    thr = rr(rng, 105, 135)
    edges: set[tuple[int, int]] = set()
    for i, (x, y) in enumerate(pts):
        near = sorted(((math.hypot(x - a, y - b), j) for j, (a, b) in enumerate(pts) if j != i))[: 2 + pick(rng, 2)]
        for d, j in near:
            if d < thr:
                edges.add((min(i, j), max(i, j)))
    adj: dict[int, list[int]] = defaultdict(list)
    for a, b in sorted(edges):
        adj[a].append(b)
        adj[b].append(a)
    order = sorted(range(len(pts)), key=lambda i: pts[i][0])
    cur = order[pick(rng, 3)]
    chain = [cur]
    while True:
        nxt = [j for j in adj[cur] if pts[j][0] > pts[cur][0] + 8 and j not in chain]
        if not nxt:
            break
        cur = nxt[pick(rng, len(nxt))]
        chain.append(cur)
    bright = {order[len(order) // 3 + pick(rng, len(order) // 3)] for _ in range(2 + pick(rng, 2))}
    if len(chain) >= 3:
        bright.add(chain[len(chain) // 2])
    dur = round(rr(rng, 7.5, 12.5), 1)
    begin = round(-rr(rng, 0, dur), 1)
    rev = rng.random() < 0.4
    cpts = [pts[i] for i in (chain[::-1] if rev else chain)]
    gpath = "M" + " L".join(f"{x:.1f},{y:.1f}" for x, y in cpts)
    pad = 32  # transparent breathing room above the panel keeps the vertical rhythm even
    s = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H + pad}" viewBox="0 {-pad} {W} {H + pad}" '
         f'role="presentation" aria-hidden="true" font-family="{FONT}">\n')
    s += (f'<defs><linearGradient id="bg" x1="0" y1="0" x2="1" y2="0.35"><stop offset="0" stop-color="#050b0c"/>'
          f'<stop offset="0.45" stop-color="#0a1d21"/><stop offset="1" stop-color="#061214"/></linearGradient>'
          f'<radialGradient id="lg" cx="0.22" cy="0.5" r="0.5"><stop offset="0" stop-color="{node}" stop-opacity="0.16"/>'
          f'<stop offset="1" stop-color="{node}" stop-opacity="0"/></radialGradient>'
          f'<linearGradient id="fade" x1="0" x2="1" y1="0" y2="0"><stop offset="0" stop-color="#fff" stop-opacity="0"/>'
          f'<stop offset="{(x0 - 70) / W:.3f}" stop-color="#fff" stop-opacity="0"/><stop offset="{(x0 + 130) / W:.3f}" stop-color="#fff" stop-opacity="1"/>'
          f'<stop offset="1" stop-color="#fff" stop-opacity="1"/></linearGradient><mask id="m"><rect width="{W}" height="{H}" fill="url(#fade)"/></mask>'
          f'<linearGradient id="rule" x1="0" x2="1" y1="0" y2="0"><stop offset="0" stop-color="{node}" stop-opacity="0.55"/>'
          f'<stop offset="1" stop-color="{node}" stop-opacity="0"/></linearGradient>'
          f'<linearGradient id="top" x1="0" x2="1" y1="0" y2="0"><stop offset="0" stop-color="{node}" stop-opacity="0"/>'
          f'<stop offset="0.3" stop-color="{node}" stop-opacity="0.35"/><stop offset="1" stop-color="{node}" stop-opacity="0"/></linearGradient>'
          f'<radialGradient id="halo"><stop offset="0" stop-color="{node}" stop-opacity="0.5"/><stop offset="0.45" stop-color="{node}" stop-opacity="0.16"/>'
          f'<stop offset="1" stop-color="{node}" stop-opacity="0"/></radialGradient>'
          f'<radialGradient id="glow"><stop offset="0" stop-color="{node}" stop-opacity="0.9"/><stop offset="0.4" stop-color="{node}" stop-opacity="0.3"/>'
          f'<stop offset="1" stop-color="{node}" stop-opacity="0"/></radialGradient>'
          f'<clipPath id="c"><rect x="0.5" y="0.5" width="{W - 1}" height="{H - 1}" rx="14"/></clipPath></defs>\n')
    s += f'<g clip-path="url(#c)">\n<rect width="{W}" height="{H}" fill="url(#bg)"/>\n<rect width="{W}" height="{H}" fill="url(#lg)"/>\n'
    s += glass_fill("gx", 0, 0, W, H, 14, t, f"banner-{name}", edge=False, clip=False)
    s += f'<rect x="0" y="0" width="{W}" height="1" fill="url(#top)"/>\n<g mask="url(#m)">\n'
    for a, b in sorted(edges):
        s += (f'<line x1="{pts[a][0]:.1f}" y1="{pts[a][1]:.1f}" x2="{pts[b][0]:.1f}" y2="{pts[b][1]:.1f}" stroke="{node}" '
              f'stroke-width="1" stroke-opacity="{round(rr(rng, 0.22, 0.42), 2)}"/>\n')
    for i, (x, y) in enumerate(pts):
        if i in bright:
            s += f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{round(rr(rng, 9, 13), 1)}" fill="url(#halo)"/>\n'
            s += f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{round(rr(rng, 2.8, 3.6), 1)}" fill="{node}"/>\n'
        else:
            s += f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{round(rr(rng, 1.5, 2.5), 1)}" fill="{node}" fill-opacity="{round(rr(rng, 0.55, 0.85), 2)}"/>\n'
    if len(cpts) >= 2:
        s += (f'<circle r="{round(rr(rng, 9, 12), 1)}" fill="url(#glow)" opacity="0">'
              f'<animateMotion dur="{dur}s" begin="{begin}s" repeatCount="indefinite" path="{gpath}" calcMode="linear"/>'
              f'<animate attributeName="opacity" values="0;0.8;0.8;0" keyTimes="0;0.15;0.85;1" dur="{dur}s" begin="{begin}s" repeatCount="indefinite"/></circle>\n')
    s += '</g>\n'
    nlen = len(title) * 23.5
    s += f'<text x="34" y="52" font-size="15" font-weight="500" letter-spacing="2" fill="{node}" fill-opacity="0.9">{index}</text>\n'
    s += f'<line x1="72" y1="32" x2="72" y2="68" stroke="{node}" stroke-opacity="0.35"/>\n'
    s += (f'<text x="94" y="50" font-size="25" font-weight="500" letter-spacing="7" fill="#e8f1f3" '
          f'textLength="{nlen:.0f}" lengthAdjust="spacing">{escape(title)}</text>\n')
    s += f'<text x="95" y="74" font-size="14.5" font-weight="300" letter-spacing="1.5" fill="#8fa8ae">{escape(sub)}</text>\n'
    s += f'<line x1="{94 + nlen + 20:.0f}" y1="41" x2="{min(x0 - 10, 94 + nlen + 220):.0f}" y2="41" stroke="url(#rule)" stroke-width="1"/>\n'
    s += f'</g>\n<rect x="0.5" y="0.5" width="{W - 1}" height="{H - 1}" rx="14" fill="none" stroke="{BANNER_BORDER[tn]}"/>\n'
    s += glass_edge("gx", 0, 0, W, H, 14, {**t, "panel": "#060c0d"}) + "</svg>\n"
    return s


# ---------------------------------------------------------------- phone variants
# Compact 320-wide versions of every wide graphic, selected in the README with a (max-width: 600px) <source>.
# Same obsidian style and palette; items are stacked so text stays at a normal reading size on a phone.
PW = 320


def wrap_px(text: str, fs: float, maxw: float, k: float = 0.55) -> list[str]:
    import textwrap
    return textwrap.wrap(text, max(8, int(maxw / (fs * k))))


def phone_head(h: int, title: str, desc: str, vb_y: int = 0, vb_h: int | None = None) -> str:
    vh = vb_h if vb_h is not None else h
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{PW}" height="{vh}" viewBox="0 {vb_y} {PW} {vh}" role="img" '
            f'aria-labelledby="t d" font-family="{FONT}">\n<title id="t">{escape(title)}</title>\n<desc id="d">{escape(desc)}</desc>\n')


def stat_cards_phone_svg(merged: list[dict], opened: list[dict], shipped: dict, t: dict) -> str:
    cards = _stat_cards(merged, opened, shipped)
    gap, ch = 12, 132
    cw = (PW - gap) / 2
    H = ch * 2 + gap
    s = phone_head(H, "Open-source summary", "; ".join(f"{c[1]} {c[0].lower()}" for c in cards))
    for i, (label, num, suffix, note) in enumerate(cards):
        x, y = (i % 2) * (cw + gap), (i // 2) * (ch + gap)
        s += f'<g transform="translate(0,{y})">\n'
        s += f'<rect x="{x + 0.5:.1f}" y="0.5" width="{cw - 1:.1f}" height="{ch - 1}" rx="12" fill="{t["panel"]}" stroke="{t["border"]}"/>\n'
        s += glass_fill(f"gp{i}", x, 0, cw, ch, 12, t, f"stat-{i}")
        for k, ln in enumerate(wrap_px(label, 10.5, cw - 32, 0.70)[:2]):
            s += f'<text x="{x + 16:.1f}" y="{26 + 14 * k}" font-size="10.5" font-weight="600" letter-spacing="1.2" fill="{t["muted"]}">{escape(ln)}</text>\n'
        s += (f'<text x="{x + 16:.1f}" y="88" font-size="40" font-weight="700" letter-spacing="-1" fill="{t["text"]}">{num}'
              + (f'<tspan dx="6" font-size="14" font-weight="400" letter-spacing="0" fill="{t["muted"]}">{suffix}</tspan>' if suffix else "")
              + '</text>\n')
        for k, ln in enumerate(wrap_px(note, 12, cw - 32)[:2]):
            s += f'<text x="{x + 16:.1f}" y="{108 + 15 * k}" font-size="12" fill="{t["muted"]}">{escape(ln)}</text>\n'
        s += '</g>\n'
    return s + "</svg>\n"


def org_bars_phone_svg(merged: list[dict], opened: list[dict], t: dict) -> str:
    rows = _org_rows(merged)
    row_h, top = 42, 96
    H = top + row_h * (len(rows) - 1) + 16 + 20
    lx0, lx1 = 16.0, 262.0
    vmax = max(c for _, c in rows) or 1
    s = phone_head(H, "Merged pull requests by organization", "; ".join(f"{n} {c}" for n, c in rows))
    s += (f'<defs><linearGradient id="bar" x1="0" x2="1" y1="0" y2="0"><stop offset="0" stop-color="{t["bar_bot"]}"/>'
          f'<stop offset="1" stop-color="{t["bar_top"]}"/></linearGradient></defs>\n')
    s += f'<rect x="0.5" y="0.5" width="{PW - 1}" height="{H - 1}" rx="12" fill="{t["panel"]}" stroke="{t["border"]}"/>\n'
    s += glass_fill("gbp", 0, 0, PW, H, 12, t, "bars")
    s += f'<text x="16" y="30" font-size="10.5" font-weight="600" letter-spacing="1.2" fill="{t["muted"]}">MERGED BY ORGANIZATION</text>\n'
    if opened:
        s += f'<text x="{PW - 16}" y="30" font-size="12" text-anchor="end" fill="{t["muted"]}">{len(opened)} in review</text>\n'
    s += f'<text x="16" y="54" font-size="16" font-weight="600" fill="{t["text"]}">Upstream pull requests merged</text>\n'
    s += f'<line x1="16" y1="68" x2="{PW - 16}" y2="68" stroke="{t["border"]}" stroke-opacity="0.8"/>\n'
    for i, (name, c) in enumerate(rows):
        ry = top + row_h * i
        bw = q((lx1 - lx0) * c / vmax)
        s += f'<text x="16" y="{ry}" font-size="13" font-weight="500" fill="{t["text"]}">{escape(name)}</text>\n'
        s += f'<rect x="{lx0}" y="{ry + 8}" width="{max(bw, 10):.1f}" height="8" rx="4" fill="url(#bar)"/>\n'
        s += f'<text x="{lx0 + max(bw, 10) + 8:.1f}" y="{ry + 16}" font-size="13" font-weight="600" fill="{t["text"]}">{c}</text>\n'
    return s + "</svg>\n"


def flow_phone_svg(t: dict) -> str:
    summary = " ".join(f"{n}. {' '.join(tl)}: {body}" for n, tl, body, _ in FLOW_STEPS)
    blocks, y = [], 10
    for num, title, body, icon in FLOW_STEPS:
        lines = wrap_px(body, 13, PW - 40)
        h = 78 + 19 * len(lines) + 18
        blocks.append((y, h, num, " ".join(title), lines, icon))
        y += h
    H = y + 6
    s = phone_head(H, "How I work: four steps", summary)
    s += f'<rect x="0.5" y="0.5" width="{PW - 1}" height="{H - 1}" rx="12" fill="{t["panel"]}" stroke="{t["border"]}"/>\n'
    s += glass_fill("gfp", 0, 0, PW, H, 12, t, "flow")
    for i, (y0, h, num, title, lines, icon) in enumerate(blocks):
        if i:
            s += f'<line x1="20" y1="{y0}" x2="{PW - 20}" y2="{y0}" stroke="{t["border"]}"/>\n'
        s += f'<text x="20" y="{y0 + 30}" font-size="12" font-weight="600" letter-spacing="2" fill="{t["accent"]}">{num}</text>\n'
        s += (f'<g transform="translate({PW - 20 - 24},{y0 + 14})" fill="none" stroke="{t["accent"]}" stroke-width="1.5" '
              f'stroke-linecap="round" stroke-linejoin="round" stroke-opacity="0.85">{FLOW_ICONS[icon]}</g>\n')
        s += f'<text x="20" y="{y0 + 56}" font-size="16" font-weight="600" fill="{t["text"]}">{escape(title)}</text>\n'
        for k, ln in enumerate(lines):
            s += f'<text x="20" y="{y0 + 80 + 19 * k}" font-size="13" fill="{t["muted"]}">{escape(ln)}</text>\n'
    return s + "</svg>\n"


def writeup_row_phone_svg(row: tuple, status: str | None, t: dict) -> str:
    repo, pr, slug, org, project, line = row
    H, PAD = 134, 8
    s = phone_head(H, f"Write-up: {project} pull request #{pr}",
                   f"{org} {project}, pull request {pr}. {line} " + (f"Shipped in {status}." if status else "Not yet in a published release."),
                   vb_h=H + PAD)
    s += f'<defs>{halo_def(t, "rh")}</defs>\n'
    s += f'<rect x="0.5" y="0.5" width="{PW - 1}" height="{H - 1}" rx="12" fill="{t["panel"]}" stroke="{t["border"]}"/>\n'
    s += glass_fill("grp", 0, 0, PW, H, 12, t, f"row-{slug}")
    s += f'<text x="16" y="26" font-size="10.5" font-weight="600" letter-spacing="1.4" fill="{t["muted"]}">{escape(org.upper())}</text>\n'
    s += f'<text x="16" y="49" font-size="17" font-weight="600" fill="{t["text"]}">{escape(project)}</text>\n'
    s += row_motif(slug, 232, 14, 72, 26, t)
    for k, ln in enumerate(wrap_px(line, 13, PW - 32, 0.56)[:2]):
        s += f'<text x="16" y="{73 + 18 * k}" font-size="13" fill="{t["text"]}">{escape(ln)}</text>\n'
    s += f'<line x1="16" y1="104" x2="{PW - 16}" y2="104" stroke="{t["border"]}" stroke-opacity="0.8"/>\n'
    rel = (f'<tspan fill="{t["accent"]}" font-weight="600">Shipped in {escape(status)}</tspan>' if status
           else f'<tspan>Not yet in a release</tspan>')
    s += f'<text x="16" y="123" font-size="12" fill="{t["muted"]}">#{pr}  \u00b7  {rel}</text>\n'
    s += f'<text x="{PW - 16}" y="123" font-size="12" font-weight="600" text-anchor="end" fill="{t["accent"]}">Case study \u2192</text>\n'
    return s + "</svg>\n"


def banner_phone_svg(t: dict, tn: str, name: str, index: str, title: str, sub: str) -> str:
    rng = rng_for(f"banner-phone-{name}")
    H, pad, node = 64, 24, "#63c6d3"
    x0 = 238.0
    cols, rows = 4 + pick(rng, 2), 3
    pts: list[tuple[float, float]] = []
    for c in range(cols):
        for r in range(rows):
            if rng.random() < 0.25:
                continue
            x = x0 + (PW - 14 - x0) * (c + 0.5) / cols + rr(rng, -0.3, 0.3) * (PW - x0) / cols
            y = 10 + (H - 20) * (r + 0.5) / rows + rr(rng, -5, 5)
            pts.append((q(clamp(x, x0, PW - 10)), q(clamp(y, 8, H - 8))))
    edges: set[tuple[int, int]] = set()
    for i, (x, y) in enumerate(pts):
        near = sorted(((math.hypot(x - a, y - b), j) for j, (a, b) in enumerate(pts) if j != i))[:2]
        for d, j in near:
            if d < 38:
                edges.add((min(i, j), max(i, j)))
    order = sorted(range(len(pts)), key=lambda i: pts[i][0])
    bright = {order[len(order) // 3 + pick(rng, max(1, len(order) // 3))]} if order else set()
    s = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{PW}" height="{H + pad}" viewBox="0 {-pad} {PW} {H + pad}" '
         f'role="presentation" aria-hidden="true" font-family="{FONT}">\n')
    s += (f'<defs><linearGradient id="bg" x1="0" y1="0" x2="1" y2="0.35"><stop offset="0" stop-color="#050b0c"/>'
          f'<stop offset="0.45" stop-color="#0a1d21"/><stop offset="1" stop-color="#061214"/></linearGradient>'
          f'<radialGradient id="lg" cx="0.22" cy="0.5" r="0.5"><stop offset="0" stop-color="{node}" stop-opacity="0.16"/>'
          f'<stop offset="1" stop-color="{node}" stop-opacity="0"/></radialGradient>'
          f'<radialGradient id="halo"><stop offset="0" stop-color="{node}" stop-opacity="0.5"/><stop offset="0.45" stop-color="{node}" stop-opacity="0.16"/>'
          f'<stop offset="1" stop-color="{node}" stop-opacity="0"/></radialGradient>'
          f'<clipPath id="c"><rect x="0.5" y="0.5" width="{PW - 1}" height="{H - 1}" rx="12"/></clipPath></defs>\n')
    s += f'<g clip-path="url(#c)">\n<rect width="{PW}" height="{H}" fill="url(#bg)"/>\n<rect width="{PW}" height="{H}" fill="url(#lg)"/>\n'
    s += glass_fill("gx", 0, 0, PW, H, 12, t, f"banner-{name}", edge=False, clip=False)
    for a, b in sorted(edges):
        s += (f'<line x1="{pts[a][0]:.1f}" y1="{pts[a][1]:.1f}" x2="{pts[b][0]:.1f}" y2="{pts[b][1]:.1f}" stroke="{node}" '
              f'stroke-width="1" stroke-opacity="{round(rr(rng, 0.25, 0.45), 2)}"/>\n')
    for i, (x, y) in enumerate(pts):
        if i in bright:
            s += f'<circle cx="{x:.1f}" cy="{y:.1f}" r="8" fill="url(#halo)"/>\n<circle cx="{x:.1f}" cy="{y:.1f}" r="2.8" fill="{node}"/>\n'
        else:
            s += f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{round(rr(rng, 1.4, 2.2), 1)}" fill="{node}" fill-opacity="{round(rr(rng, 0.55, 0.85), 2)}"/>\n'
    s += f'<text x="16" y="38" font-size="12" font-weight="500" letter-spacing="2" fill="{node}" fill-opacity="0.9">{index}</text>\n'
    s += f'<line x1="42" y1="20" x2="42" y2="46" stroke="{node}" stroke-opacity="0.35"/>\n'
    s += f'<text x="54" y="30" font-size="14" font-weight="500" letter-spacing="3" fill="#e8f1f3">{escape(title)}</text>\n'
    s += f'<text x="54" y="48" font-size="10.5" font-weight="300" letter-spacing="0.6" fill="#8fa8ae">{escape(sub)}</text>\n'
    s += f'</g>\n<rect x="0.5" y="0.5" width="{PW - 1}" height="{H - 1}" rx="12" fill="none" stroke="{BANNER_BORDER[tn]}"/>\n'
    s += glass_edge("gx", 0, 0, PW, H, 12, {**t, "panel": "#060c0d"}) + "</svg>\n"
    return s


# ---------------------------------------------------------------- live work panel (open pull requests)
# One GraphQL call per run, using the token the job already has. Rows link to the pull request.
LIVE_QUERY = ('query{search(query:"is:pr is:open author:%s",type:ISSUE,first:100){nodes{... on PullRequest{number url title '
              'reviewDecision repository{nameWithOwner} commits(last:1){nodes{commit{statusCheckRollup{state}}}}}}}}' % AUTHOR)
LIVE_STATE = ROOT / "data" / "live-status.json"
REVIEW_LABEL = {"APPROVED": "Approved", "CHANGES_REQUESTED": "In review", "REVIEW_REQUIRED": "In review", None: "In review"}
CHECK_LABEL = {"SUCCESS": "Passing"}  # anything not passing shows nothing


def live_status() -> dict | None:
    """Review decision and check state for every open pull request, or None if GitHub did not answer."""
    d = _gh_json_soft(["api", "graphql", "-f", f"query={LIVE_QUERY}"])
    nodes = (((d or {}).get("data") or {}).get("search") or {}).get("nodes")
    if nodes is None:
        return None
    out = {}
    for n in nodes:
        if not n or not n.get("number"):
            continue
        commits = (n.get("commits") or {}).get("nodes") or []
        roll = (((commits[0].get("commit") or {}).get("statusCheckRollup") or {}).get("state")) if commits else None
        out[(n["repository"]["nameWithOwner"].lower(), n["number"])] = dict(title=n.get("title") or "", review=n.get("reviewDecision"), checks=roll)
    return out


def live_items(opened: list[dict], status: dict) -> list[dict]:
    items = []
    for p in sorted(opened, key=lambda p: (org_rank(p["owner"]), p["project"].lower(), p["number"])):
        st = status.get((p["repo"].lower(), p["number"]))
        if st is None:
            continue  # not verified this run: show nothing rather than guess
        items.append(dict(org=org_name(p["owner"]), project=p["project"], number=p["number"], url=p["url"],
                          title=st["title"], review=REVIEW_LABEL.get(st["review"], "In review"),
                          checks=CHECK_LABEL.get(st["checks"], "")))
    return items


def _is_good(value: str) -> bool:
    return value in ("Approved", "Passing")


def live_row_svg(it: dict, t: dict) -> str:
    import textwrap
    W, H, PAD = 1200, 84, 8
    title = textwrap.shorten(it["title"], 54, placeholder="\u2026")
    s = svg_head(W, H, f"Open pull request: {it['project']} #{it['number']}",
                 f"{it['org']} {it['project']} pull request {it['number']}: {it['title']}. Review: {it['review']}." + (f" Checks: {it['checks']}." if it['checks'] else ""),
                 t, vb_h=H + PAD)
    s += f'<rect x="0.5" y="0.5" width="{W - 1}" height="{H - 1}" rx="14" fill="{t["panel"]}" stroke="{t["border"]}"/>\n'
    s += glass_fill("gl", 0, 0, W, H, 14, t, f"live-{it['project']}-{it['number']}")
    s += f'<text x="32" y="34" font-size="12" font-weight="600" letter-spacing="2" fill="{t["muted"]}">{escape(it["org"].upper())}</text>\n'
    s += f'<text x="32" y="62" font-size="22" font-weight="600" fill="{t["text"]}">{escape(it["project"])}</text>\n'
    s += f'<text x="330" y="38" font-size="17" fill="{t["text"]}">{escape(title)}</text>\n'
    s += f'<text x="330" y="64" font-size="14" fill="{t["muted"]}">Pull request #{it["number"]}</text>\n'
    for x, label, val in ((800, "REVIEW", it["review"]), (990, "CHECKS", it["checks"])):
        if not val:
            continue
        s += f'<text x="{x}" y="34" font-size="12" font-weight="600" letter-spacing="2" fill="{t["muted"]}">{label}</text>\n'
        col = t["accent"] if _is_good(val) else t["text"]
        s += f'<text x="{x}" y="62" font-size="17" font-weight="600" fill="{col}">{escape(val)}</text>\n'
    s += f'<text x="{W - 32}" y="52" font-size="20" text-anchor="end" fill="{t["accent"]}">\u2192</text>\n'
    return s + "</svg>\n"


def live_row_phone_svg(it: dict, t: dict) -> str:
    import textwrap
    H, PAD = 134, 8
    title = textwrap.shorten(it["title"], 84, placeholder="\u2026")
    s = phone_head(H, f"Open pull request: {it['project']} #{it['number']}",
                   f"{it['org']} {it['project']} pull request {it['number']}: {it['title']}. Review: {it['review']}." + (f" Checks: {it['checks']}." if it['checks'] else ""),
                   vb_h=H + PAD)
    s += f'<rect x="0.5" y="0.5" width="{PW - 1}" height="{H - 1}" rx="12" fill="{t["panel"]}" stroke="{t["border"]}"/>\n'
    s += glass_fill("glp", 0, 0, PW, H, 12, t, f"live-{it['project']}-{it['number']}")
    s += f'<text x="16" y="26" font-size="10.5" font-weight="600" letter-spacing="1.4" fill="{t["muted"]}">{escape(it["org"].upper())}</text>\n'
    s += f'<text x="16" y="49" font-size="17" font-weight="600" fill="{t["text"]}">{escape(it["project"])}</text>\n'
    for k, ln in enumerate(wrap_px(title, 13, PW - 32, 0.56)[:2]):
        s += f'<text x="16" y="{73 + 18 * k}" font-size="13" fill="{t["text"]}">{escape(ln)}</text>\n'
    s += f'<line x1="16" y1="104" x2="{PW - 16}" y2="104" stroke="{t["border"]}" stroke-opacity="0.8"/>\n'
    rc = t["accent"] if _is_good(it["review"]) else t["muted"]
    s += (f'<text x="16" y="123" font-size="12" fill="{t["muted"]}">#{it["number"]}  \u00b7  '
          f'<tspan fill="{rc}" font-weight="600">{escape(it["review"])}</tspan></text>\n')
    if it["checks"]:
        s += (f'<text x="{PW - 16}" y="123" font-size="12" text-anchor="end" fill="{t["muted"]}">Checks '
              f'<tspan fill="{t["accent"]}" font-weight="600">{escape(it["checks"].lower())}</tspan></text>\n')
    return s + "</svg>\n"


def live_panel_md(items: list[dict], updated: str) -> str:
    if not items:
        return "No open pull requests right now."
    lines = ["<p>"]
    for i, it in enumerate(items, 1):
        base = f"live-pr-{i:02d}"
        alt = f"{it['project']} pull request #{it['number']}: {it['title']}. Review: {it['review']}." + (f" Checks: {it['checks']}." if it['checks'] else "")
        lines.append(f'<a href="{it["url"]}"><picture>\n{phone_sources(base)}  <source media="(prefers-color-scheme: dark)" srcset="assets/{base}-dark.svg">\n'
                     f'  <img src="assets/{base}-light.svg" alt="{esc_attr(alt)}" width="100%">\n</picture></a>')
    lines.append("</p>\n")
    lines.append(f"<sub>Status last changed {updated}. Review and check state come from GitHub and refresh once a day.</sub>")
    return "\n".join(lines)


def live_updated(items: list[dict]) -> str:
    """Time the displayed status last changed; rewritten only when something visible changes, so quiet days make no commit."""
    import hashlib
    fp = hashlib.sha256(json.dumps(items, sort_keys=True).encode()).hexdigest()[:16]
    cur = json.loads(LIVE_STATE.read_text()) if LIVE_STATE.exists() else {}
    if cur.get("fingerprint") != fp:
        cur = dict(fingerprint=fp, updated=dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
        write_if_changed(LIVE_STATE, json.dumps(cur, indent=2) + "\n")
    d = local_dt(cur["updated"])
    return d.strftime("%b %-d, %Y, %-I:%M %p") + " CT"


# ---------------------------------------------------------------- expandable write-up summaries
WRITEUP_SUMMARY = {
    "cudaq-pulse-152": "This pull request adds 26 lines of tests to one file and changes no library code. They cover the values, error paths and wait cap listed in the maintainers' issue, and each covered branch was broken in turn to confirm a test fails.",
    "nemo-agent-toolkit-2428": "When a backend rejected a per-request model override, the ReAct agent passed on the provider's unclear error. It now names the rejected model. The same write-up covers two other NeMo Agent Toolkit fixes merged that week.",
    "nemo-agent-toolkit-2519": "The ReAct agent did not check the model's finish reason, so a reply cut off at the token limit was parsed as complete. It now raises a clear error in that case, on the first call and inside the tool loop, matching the tool-calling agent. Two regression tests fail without the fix and pass with it.",
    "buffa-713": "Issue #709 listed documentation gaps, an unclear MessageSet error message and a wrong protoc version for edition 2024. One pull request applied the whole checklist, with a test and a changelog fragment for the reworded error. It was merged on Oct 14, 2026.",
    "astryx-7528": "A field inside GridSpan, such as a Tokenizer holding a long token, grew past its grid cell instead of truncating. One declaration on GridSpan's base style, grid-template-columns: minmax(0, 1fr), lets the column fill the span without growing to fit its content. The change includes a Grid story and a changeset.",
    "ferret-scan-760": "For a URL such as ?token=a&next=b, the scanner captured the whole remainder as the secret, which fed the finding hash and suppressions. The match is now split at the &key= separators so each parameter's value is matched on its own, in the same single pass. Values elsewhere, including passwords that contain &x=, are unchanged.",
    "agent-of-empires-4477": "A large notice timeout made web notices disappear almost at once, because browsers treat a setTimeout delay above 2^31 - 1 ms as zero. The setting is now capped and the web timer clamps its delay to the browser limit, so older saved configs still work. Defaults and the terminal UI are unchanged.",
    "lodestar-10383": "Before genesis the clock epoch is -1, so the guard in getAttesterDuties returned 400 for epoch 1 to every validator client started early. The guard now compares against the greater of the clock epoch and the genesis epoch, and getPtcDuties got the same change. Two new unit files cover near and distant genesis; no interop devnet was run.",
    "reth-27899": "Starting with --disable-auth-server still loaded or created a JWT secret file, causing needless disk writes and a startup failure when a configured path was missing. The launcher now skips that file access and uses an in-memory random secret. A launch regression test covers the default and a missing explicit path.",
    "cudaq-pulse-792": "Controller checked its clock with a comparison that let an infinite clock and True through, and failed with a raw TypeError for a string or list. It now checks the type and then the value, and names the field and the value. New tests cover the refused and accepted values, and each covered branch was broken in turn to confirm a test catches it.",
    "nodewright-1127": "make run in operator/ ignored AGENT_IMAGE and started with the agentless stand-in image without saying so. It now prints a warning, only when run was named directly, the make is top-level, AGENT_IMAGE is set and RUN_AGENT_IMAGE is still the default, so test targets stay quiet. Six dry-run commands from the issue check when the warning appears.",
    "cudf-25635": "pylibcudf bit_cast copied its result into a new column, while libcudf returns a view of the input. It now returns a view that shares the input's memory and keeps the input alive. The unused stream and memory resource arguments are deprecated with a FutureWarning, and the cudf-polars callers no longer pass them.",
}


def writeup_details_md(merged: list[dict], shipped: dict) -> str:
    by_key = {(p["repo"].lower(), p["number"]): p for p in merged}
    blocks = []
    for repo, pr, slug, org, project, line in WRITEUP_INDEX:
        p = by_key.get((repo.lower(), pr))
        if not p or not (WRITEUPS / f"{slug}.md").exists() or slug not in WRITEUP_SUMMARY:
            continue
        rel = (shipped.get(f"{repo}#{pr}") or {}).get("release")
        links = f"[Read the write-up](writeups/{slug}.md) \u00b7 [View pull request #{pr}]({p['url']})"
        if rel:
            links += f" \u00b7 Shipped in [{release_label(rel['tag'])}]({rel['url']})"
        blocks.append(f"<details>\n<summary><b>{escape(project)}</b> #{pr}: {escape(line)}</summary>\n\n"
                      f"{WRITEUP_SUMMARY[slug]}\n\n{links}\n\n</details>")
    return "\n\n".join(blocks)


# ---------------------------------------------------------------- shipped-in releases

RELEASE_CACHE = ROOT / "data" / "release-cache.json"
PRERELEASE_TAG = re.compile(r"(alpha|beta|rc\d*$|rc\.|[-.]dev|nightly|snapshot|preview|\d+a$)", re.I)
_calls = [0]


def _gh_json_soft(args: list[str]):
    _calls[0] += 1
    out = subprocess.run(["gh", *args], capture_output=True, text=True)
    if out.returncode != 0 or not out.stdout.strip():
        return None
    try:
        return json.loads(out.stdout)
    except json.JSONDecodeError:
        return None


def version_key(tag: str):
    return tuple(int(x) for x in re.findall(r"\d+", tag.split("@")[-1]))


def tag_series(tag: str) -> str:
    """Prefix that groups tags of one component, e.g. 'operator/' in nodewright, '@cloudflare/kumo@' in kumo."""
    if "@" in tag:
        return tag.rsplit("@", 1)[0] + "@"
    if "/" in tag:
        return tag.rsplit("/", 1)[0] + "/"
    return ""


def stable_releases(repo: str) -> list[dict]:
    rels = _gh_json_soft(["api", f"repos/{repo}/releases?per_page=100"]) or []
    out = []
    for r in rels:
        tag = r.get("tag_name") or ""
        if r.get("draft") or r.get("prerelease") or PRERELEASE_TAG.search(tag):
            continue
        out.append(dict(tag=tag, published=r.get("published_at") or "", url=r.get("html_url") or ""))
    return sorted(out, key=lambda x: version_key(x["tag"]))


def compare_status(repo: str, tag: str, sha: str):
    d = _gh_json_soft(["api", f"repos/{repo}/compare/{tag}...{sha}", "--jq", "{status: .status}"])
    return d.get("status") if d else None


def shipped_in(merged: list[dict]) -> dict[str, dict]:
    """For each merged PR, the earliest published stable release whose tag contains the merge commit.

    Verified with the compare API: tag...sha is 'behind' or 'identical' only if sha is contained in tag.
    Only PRs not yet found are re-checked on later runs (a found release never changes), so daily runs stay small.
    """
    cache = json.loads(RELEASE_CACHE.read_text()) if RELEASE_CACHE.exists() else {}
    rels_by_repo: dict[str, list[dict]] = {}
    for p in merged:
        key = f"{p['repo']}#{p['number']}"
        if key in cache and cache[key].get("release"):
            continue
        repo = p["repo"]
        pr = _gh_json_soft(["api", f"repos/{repo}/pulls/{p['number']}", "--jq",
                            "{sha: .merge_commit_sha, merged_at: .merged_at}"])
        if not pr or not pr.get("sha"):
            continue
        sha, merged_at = pr["sha"], pr.get("merged_at") or ""
        if repo not in rels_by_repo:
            rels_by_repo[repo] = stable_releases(repo)
        cands = [r for r in rels_by_repo[repo] if r["published"] and r["published"] >= merged_at]
        by_series: dict[str, list[dict]] = defaultdict(list)
        for r in cands:
            by_series[tag_series(r["tag"])].append(r)
        hits = []
        for series, rels in by_series.items():
            lo, hi, found = 0, len(rels) - 1, None
            while lo <= hi:
                mid = (lo + hi) // 2
                if compare_status(repo, rels[mid]["tag"], sha) in ("behind", "identical"):
                    found = mid
                    hi = mid - 1
                else:
                    lo = mid + 1
            if found is not None:
                hits.append(rels[found])
        best = min(hits, key=lambda r: r["published"]) if hits else None
        cache[key] = dict(sha=sha, release=best)
    write_if_changed(RELEASE_CACHE, json.dumps(dict(sorted(cache.items())), indent=2) + "\n")
    return cache


def release_label(tag: str) -> str:
    """'operator/v0.22.0' -> 'v0.22.0'; '@cloudflare/kumo@2.20.0' -> '2.20.0'."""
    m = re.search(r"\d+(?:\.\d+)+(?:[-.][\w.]+)?$", tag)
    return "v" + m.group(0) if m else tag


# ---------------------------------------------------------------- markdown pieces

def writeup_map() -> dict[tuple[str, int], str]:
    out = {}
    for f in sorted(WRITEUPS.glob("*.md")):
        m = re.search(r"-(\d+)\.md$", f.name)
        if not m:
            continue
        num = int(m.group(1))
        for um in re.finditer(r"github\.com/([^/\s]+/[^/\s]+)/pull/(\d+)", f.read_text()):
            if int(um.group(2)) == num:
                out[(um.group(1).lower(), num)] = f"writeups/{f.name}"
                break
    return out


def pr_cell(prs: list[dict], wmap) -> str:
    parts = []
    for p in prs:
        c = f"[#{p['number']}]({p['url']})"
        w = wmap.get((p["repo"].lower(), p["number"]))
        if w:
            c += f" ([case study]({w}))"
        parts.append(c)
    return " · ".join(parts)


def shipped_cell(prs: list[dict], shipped: dict) -> str:
    def tag_link(rel):
        return f"[{release_label(rel['tag'])}]({rel['url']})"
    found = [(p, (shipped.get(f"{p['repo']}#{p['number']}") or {}).get("release")) for p in prs]
    found = [(p, r) for p, r in found if r]
    if not found:
        return ""
    if len(found) == len(prs) and len({r["tag"] for _, r in found}) == 1:
        return tag_link(found[0][1])
    return " · ".join(f"[#{p['number']}]({p['url']}): {tag_link(r)}" for p, r in found)


def table(groups, wmap, shipped: dict | None = None) -> str:
    """Three columns when shipped data is shown, so the table fits a phone without sideways scrolling."""
    if shipped is None:
        lines = ["| Organization | Project | Pull requests |", "| --- | --- | --- |"]
    else:
        lines = ["| Project | Pull requests | Shipped in |", "| --- | --- | --- |"]
    for repo, org, prs in groups:
        link = f"[{repo.split('/')[1]}](https://github.com/{repo})"
        if shipped is None:
            lines.append(f"| {org} | {link} | {pr_cell(prs, wmap)} |")
        else:
            lines.append(f"| <sub>{org}</sub><br>{link} | {pr_cell(prs, wmap)} | {shipped_cell(prs, shipped)} |")
    return "\n".join(lines)


def in_review_line(groups) -> str:
    n = sum(len(g[2]) for g in groups)
    if not n:
        return "**In review now:** nothing open at the moment."
    by_org: dict[str, list[str]] = {}
    for repo, org, _ in groups:
        by_org.setdefault(org, []).append(repo.split("/")[1])
    def join(xs):
        return xs[0] if len(xs) == 1 else ", ".join(xs[:-1]) + " and " + xs[-1]
    parts = [f"{join(v)} ({k})" for k, v in by_org.items()]
    return (f"**In review now:** {n} open pull request{'s' if n != 1 else ''} in " + join(parts) + ".")


def languages_row(merged: list[dict]) -> str:
    by_lang: dict[str, list[str]] = defaultdict(list)
    for repo in sorted({p["repo"] for p in merged}):
        lang = gh_json(["api", f"repos/{repo}", "--jq", "{l: .language}"]).get("l")
        if lang:
            by_lang[lang].append(repo.split("/")[1])
    order = sorted(by_lang.items(), key=lambda kv: (-len(kv[1]), kv[0]))
    return ", ".join(f"{lang} ({', '.join(sorted(r, key=str.lower))})" for lang, r in order)


def stack_table(merged: list[dict]) -> str:
    rows = ["| Area | Technologies and where they show up |", "| --- | --- |",
            f"| **Languages** | Merged into projects in {languages_row(merged)} |"]
    rows += [f"| **{a}** | {b} |" for a, b in STACK_STATIC]
    return "\n".join(rows)


# ---------------------------------------------------------------- main

def main() -> None:
    merged = fetch_prs(["--merged"])
    opened = [p for p in fetch_prs(["--state", "open"]) if not p["draft"]]
    if not merged:
        sys.exit("no merged pull requests returned; refusing to overwrite (API problem?)")
    prev = json.loads(SNAPSHOT.read_text())["count"] if SNAPSHOT.exists() else 0
    if len(merged) < prev:
        sys.exit(f"merged count dropped from {prev} to {len(merged)}; refusing to overwrite")

    live = live_status()
    readme_text, still_missing = restore_missing_blocks(README.read_text(), live is not None)
    if still_missing:
        # Exit 0 on purpose: a failed run sends The Dill a "Run failed" alert. Nothing is written.
        print(f"::warning title=Profile not updated::README.md is missing marker block(s): {', '.join(still_missing)}. "
              "Restore the <!-- AUTO:name:start/end --> markers; no files were changed.")
        return
    wmap = writeup_map()
    mgroups, ogroups = group_by_project(merged), group_by_project(opened)

    shipped = shipped_in(merged)
    for tn, t in THEMES.items():
        write_if_changed(ASSETS / f"stats-{tn}.svg", stat_cards_svg(merged, opened, shipped, t))
        write_if_changed(ASSETS / f"merged-by-org-{tn}.svg", org_bars_svg(merged, opened, t))
        for bname, bidx, btitle, bsub in BANNER_SPECS:
            write_if_changed(ASSETS / f"banner-{bname}-{tn}.svg", banner_svg(t, tn, bname, bidx, btitle, bsub))
        for row in WRITEUP_INDEX:
            rel = (shipped.get(f"{row[0]}#{row[1]}") or {}).get("release")
            label = release_label(rel["tag"]) if rel else None
            write_if_changed(ASSETS / f"writeup-{row[2]}-{tn}.svg", writeup_row_svg(row, label, t))
        write_if_changed(ASSETS / f"how-i-work-{tn}.svg", flow_svg(t))
        write_if_changed(ASSETS / f"stats-phone-{tn}.svg", stat_cards_phone_svg(merged, opened, shipped, t))
        write_if_changed(ASSETS / f"merged-by-org-phone-{tn}.svg", org_bars_phone_svg(merged, opened, t))
        write_if_changed(ASSETS / f"how-i-work-phone-{tn}.svg", flow_phone_svg(t))
        for bname, bidx, btitle, bsub in BANNER_SPECS:
            write_if_changed(ASSETS / f"banner-{bname}-phone-{tn}.svg", banner_phone_svg(t, tn, bname, bidx, btitle, bsub))
        for row in WRITEUP_INDEX:
            rel = (shipped.get(f"{row[0]}#{row[1]}") or {}).get("release")
            label = release_label(rel["tag"]) if rel else None
            write_if_changed(ASSETS / f"writeup-{row[2]}-phone-{tn}.svg", writeup_row_phone_svg(row, label, t))

    live_md = None
    if live is not None:
        items = live_items(opened, live)
        keep = set()
        for tn, t in THEMES.items():
            for i, it in enumerate(items, 1):
                write_if_changed(ASSETS / f"live-pr-{i:02d}-{tn}.svg", live_row_svg(it, t))
                write_if_changed(ASSETS / f"live-pr-{i:02d}-phone-{tn}.svg", live_row_phone_svg(it, t))
                keep |= {f"live-pr-{i:02d}-{tn}.svg", f"live-pr-{i:02d}-phone-{tn}.svg"}
        for old in sorted(ASSETS.glob("live-pr-*.svg")):
            if old.name not in keep:
                old.unlink()
                changed_files.append(str(old.relative_to(ROOT)))
        live_md = live_panel_md(items, live_updated(items))

    text = readme_text
    text = replace_block(text, "in-review-line", in_review_line(ogroups))
    text = replace_block(text, "merged-table", table(mgroups, wmap, shipped))
    if live_md is not None:
        text = replace_block(text, "review-table", live_md)  # else keep yesterday's panel rather than guess
    text = replace_block(text, "stack", stack_table(merged))
    text = replace_block(text, "writeup-index", writeup_index_md(merged))
    text = replace_block(text, "writeup-details", writeup_details_md(merged, shipped))
    write_if_changed(README, text)
    write_if_changed(SNAPSHOT, json.dumps({"count": len(merged), "open": len(opened)}, indent=2) + "\n")

    print(f"merged={len(merged)} open={len(opened)} orgs={len({p['owner'] for p in merged})} api_calls={_calls[0]}")
    print("changed: " + (", ".join(changed_files) if changed_files else "nothing"))


if __name__ == "__main__":
    main()
