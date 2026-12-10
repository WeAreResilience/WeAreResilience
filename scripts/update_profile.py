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
CARDS = [
    ("NVIDIA/cudaq-pulse", 152, "NVIDIA", "cudaq-pulse",
     ["Known-value tests for", "calibration helpers"],
     ["Rabi, Ramsey and survival helpers",
      "checked against known values.",
      "One test file, +26 lines.",
      "Each covered branch was broken",
      "in turn; every break failed a test."]),
    ("ChainSafe/lodestar", 10383, "ChainSafe", "lodestar",
     ["Pre-genesis attester duties", "for an Ethereum client"],
     ["Validators got a 400 on startup",
      "before genesis. The guard now",
      "clamps to the genesis epoch.",
      "6 of 12 new cases fail without",
      "the fix. Shipped in v2.0.0."]),
    ("NVIDIA/NeMo-Agent-Toolkit", 2519, "NVIDIA", "NeMo Agent Toolkit",
     ["ReAct agent stops on", "truncated model output"],
     ["A reply cut off at max_tokens was",
      "parsed as complete. The agent now",
      "raises a clear error instead.",
      "Two regression tests fail before",
      "the fix and pass after it."]),
]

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


def replace_block(text: str, name: str, body: str) -> str:
    pat = re.compile(rf"(<!-- AUTO:{name}:start -->).*?(<!-- AUTO:{name}:end -->)", re.S)
    if not pat.search(text):
        sys.exit(f"missing marker block: {name}")
    return pat.sub(lambda m: m.group(1) + "\n" + body + "\n" + m.group(2), text)


def picture(base: str, alt: str, extra: str = "") -> str:
    return (f'<picture>\n  <source media="(prefers-color-scheme: dark)" srcset="assets/{base}-dark.svg">\n'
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

def stat_cards_svg(merged: list[dict], opened: list[dict], shipped: dict, t: dict) -> str:
    """One row of four dashboard cards: merged, organizations, in review, shipped in a published release."""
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
    W, H, gap = 1200, 148, 20
    cw = (W - gap * 3) / 4
    s = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" role="img" '
         f'aria-label="{esc_attr("Open-source summary: " + "; ".join(f"{c[1]} {c[0].lower()}" for c in cards))}" font-family="{FONT}">\n')
    s += f'<title>{escape("Open-source summary")}</title>\n<defs>{halo_def(t)}'
    s += (f'<linearGradient id="ln" x1="0" x2="1" y1="0" y2="0"><stop offset="0" stop-color="{t["accent"]}" stop-opacity="0.9"/>'
          f'<stop offset="1" stop-color="{t["accent"]}" stop-opacity="0"/></linearGradient></defs>\n')
    for i, (label, num, suffix, note) in enumerate(cards):
        x = i * (cw + gap)
        s += f'<rect x="{x + 0.5:.1f}" y="0.5" width="{cw - 1:.1f}" height="{H - 1}" rx="12" fill="{t["panel"]}" stroke="{t["border"]}"/>\n'
        s += f'<rect x="{x + 24:.1f}" y="1" width="{cw * 0.34:.1f}" height="2" rx="1" fill="url(#ln)"/>\n'
        s += (f'<text x="{x + 24:.1f}" y="40" font-size="13" font-weight="600" letter-spacing="2" fill="{t["muted"]}">{label}</text>\n')
        s += (f'<text x="{x + 24:.1f}" y="94" font-size="54" font-weight="700" letter-spacing="-1.5" fill="{t["text"]}">{num}'
              + (f'<tspan dx="10" font-size="18" font-weight="400" letter-spacing="0" fill="{t["muted"]}">{suffix}</tspan>' if suffix else "")
              + '</text>\n')
        s += f'<text x="{x + 24:.1f}" y="124" font-size="14" fill="{t["muted"]}">{escape(note)}</text>\n'
    s += "</svg>\n"
    return s


# ---- merged by organization (horizontal bars)

def org_bars_svg(merged: list[dict], opened: list[dict], t: dict) -> str:
    """Minimal horizontal bar chart of merged pull requests by organization, in the stat-card style. No dots or nodes."""
    counts: dict[str, int] = defaultdict(int)
    for p in merged:
        counts[p["owner"]] += 1
    others = sorted([o for o in counts if o.lower() != "nvidia"], key=lambda o: (-counts[o], org_name(o).lower()))
    rows: list[tuple[str, int]] = [(org_name(o), counts[o]) for o in counts if o.lower() == "nvidia"]
    rows += [(org_name(o), counts[o]) for o in others]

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
          f'<linearGradient id="ln" x1="0" x2="1" y1="0" y2="0"><stop offset="0" stop-color="{t["accent"]}" stop-opacity="0.9"/>'
          f'<stop offset="1" stop-color="{t["accent"]}" stop-opacity="0"/></linearGradient></defs>\n')
    s += f'<rect x="0.5" y="0.5" width="{W - 1}" height="{H - 1}" rx="12" fill="{t["panel"]}" stroke="{t["border"]}"/>\n'
    s += f'<rect x="24" y="1" width="97.9" height="2" rx="1" fill="url(#ln)"/>\n'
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


# ---- case-study cards

CARD_LAYOUTS = ["chain", "fan", "cluster"]  # one distinct corner constellation per card


def card_corner(slug: str, layout: str, t: dict) -> str:
    rng = rng_for(f"card-{slug}")
    nodes: list[tuple[float, float, float]] = []   # x, y, r
    edges: list[tuple[int, int]] = []
    if layout == "chain":
        n = 5 + pick(rng, 2)
        xs = [150 + (270 - 150) * i / (n - 1) + rr(rng, -5, 5) for i in range(n)]
        for i, x in enumerate(xs):
            nodes.append((q(x), q(rr(rng, 5, 21)), rr(rng, 1.8, 2.8)))
            if i:
                edges.append((i - 1, i))
        nodes.append((q(nodes[2][0] + rr(rng, 6, 14)), q(rr(rng, 2, 5)), 1.7))
        edges.append((2, len(nodes) - 1))
    elif layout == "fan":
        hub = (q(rr(rng, 232, 250)), q(rr(rng, 6, 10)), 3.0)
        nodes.append(hub)
        for i in range(4 + pick(rng, 2)):
            ang = rr(rng, math.pi * 0.62, math.pi * 1.0) if i % 4 != 3 else rr(rng, 0.2, 0.7)
            d = rr(rng, 22, 80)
            nodes.append((q(clamp(hub[0] + math.cos(ang) * d, 120, 272)), q(clamp(hub[1] + abs(math.sin(ang)) * d * 0.35 + 2, 3, 25)), rr(rng, 1.7, 2.5)))
            edges.append((0, i + 1))
    else:  # cluster
        cx, cy = rr(rng, 226, 246), rr(rng, 11, 15)
        for i in range(5 + pick(rng, 2)):
            a = rr(rng, 0, 2 * math.pi)
            d = rr(rng, 6, 30)
            nodes.append((q(clamp(cx + math.cos(a) * d * 1.5, 150, 272)), q(clamp(cy + math.sin(a) * d * 0.55, 3, 24)), rr(rng, 1.8, 2.8)))
        for i in range(1, len(nodes)):
            edges.append((i - 1, i))
        edges.append((0, len(nodes) - 1))
    out = ""
    for a, b in edges:
        out += (f'<line x1="{nodes[a][0]:.1f}" y1="{nodes[a][1]:.1f}" x2="{nodes[b][0]:.1f}" y2="{nodes[b][1]:.1f}" '
                f'stroke="url(#cf)" stroke-width="{STROKE}" stroke-opacity="{rr(rng, 0.5, 0.8):.2f}" stroke-linecap="round"/>\n')
    glow_i = max(range(len(nodes)), key=lambda i: nodes[i][0] + rr(rng, 0, 30))
    for i, (x, y, r) in enumerate(nodes):
        out += net_node(x, y, t, r=round(r, 1), glow=(i == glow_i), hr=round(rr(rng, 6.5, 9), 1))
    return out


def card_svg(card, merged_date: str | None, t: dict, idx: int = 0) -> str:
    repo, num, org, proj, title, body = card
    W, H = 280, 268
    slug = f"{repo.split('/')[1].lower()}-{num}"
    s = svg_open(W, H, f"Case study: {org} {proj} pull request {num}. " + " ".join(title), t)
    s += (f'<defs>{halo_def(t)}<linearGradient id="cf" gradientUnits="userSpaceOnUse" x1="120" y1="0" x2="276" y2="0">'
          f'<stop offset="0" stop-color="{t["node"]}" stop-opacity="0"/><stop offset="1" stop-color="{t["node"]}" stop-opacity="1"/></linearGradient>'
          f'<clipPath id="c"><rect x="0.5" y="0.5" width="{W-1}" height="{H-1}" rx="10"/></clipPath></defs>\n')
    s += panel(W, H, t, rx=10)
    s += '<g clip-path="url(#c)">\n' + card_corner(slug, CARD_LAYOUTS[idx % len(CARD_LAYOUTS)], t) + "</g>\n"
    s += f'<text x="20" y="42" font-size="10" font-weight="700" letter-spacing="0.9" fill="{t["accent"]}">{escape(org.upper())}  /  {escape(proj.upper())}</text>\n'
    s += f'<text x="{W-20}" y="42" font-size="11" font-weight="600" text-anchor="end" fill="{t["muted"]}">#{num}</text>\n'
    y = 70
    for ln in title:
        s += f'<text x="20" y="{y}" font-size="16" font-weight="700" fill="{t["text"]}">{escape(ln)}</text>\n'
        y += 21
    s += f'<line x1="20" y1="{y-4}" x2="{W-20}" y2="{y-4}" stroke="{t["border"]}"/>\n'
    y += 18
    for ln in body:
        s += f'<text x="20" y="{y}" font-size="12.3" fill="{t["body"]}">{escape(ln)}</text>\n'
        y += 17.5
    fy = H - 20
    if merged_date:
        pw = 16 + len(merged_date) * 6.1 + 14
        s += f'<rect x="20" y="{fy-14}" width="{pw:.0f}" height="20" rx="10" fill="none" stroke="{t["accent2"]}"/>\n'
        s += f'<text x="{20+pw/2:.0f}" y="{fy}" font-size="11" font-weight="600" text-anchor="middle" fill="{t["accent"]}">{escape(merged_date)}</text>\n'
    s += f'<text x="{W-20}" y="{fy}" font-size="11.5" font-weight="600" text-anchor="end" fill="{t["text"]}">Case study  &#8594;</text>\n'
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
    s += f'</g>\n<rect x="0.5" y="0.5" width="{W - 1}" height="{H - 1}" rx="14" fill="none" stroke="{BANNER_BORDER[tn]}"/>\n</svg>\n'
    return s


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
    if shipped is None:
        lines = ["| Organization | Project | Pull requests |", "| --- | --- | --- |"]
    else:
        lines = ["| Organization | Project | Pull requests | Shipped in |", "| --- | --- | --- | --- |"]
    for repo, org, prs in groups:
        row = f"| {org} | [{repo.split('/')[1]}](https://github.com/{repo}) | {pr_cell(prs, wmap)} |"
        if shipped is not None:
            row += f" {shipped_cell(prs, shipped)} |"
        lines.append(row)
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

    wmap = writeup_map()
    mgroups, ogroups = group_by_project(merged), group_by_project(opened)

    shipped = shipped_in(merged)
    for tn, t in THEMES.items():
        write_if_changed(ASSETS / f"stats-{tn}.svg", stat_cards_svg(merged, opened, shipped, t))
        write_if_changed(ASSETS / f"merged-by-org-{tn}.svg", org_bars_svg(merged, opened, t))
        for bname, bidx, btitle, bsub in BANNER_SPECS:
            write_if_changed(ASSETS / f"banner-{bname}-{tn}.svg", banner_svg(t, tn, bname, bidx, btitle, bsub))
        for ci, card in enumerate(CARDS):
            hit = next((p for p in merged if p["repo"].lower() == card[0].lower() and p["number"] == card[1]), None)
            date = f"Merged {local_dt(hit['closed']):%b} {local_dt(hit['closed']).day}, {local_dt(hit['closed']).year}" if hit else None
            slug = f"{card[0].split('/')[1].lower()}-{card[1]}"
            write_if_changed(ASSETS / f"card-{slug}-{tn}.svg", card_svg(card, date, t, ci))

    text = README.read_text()
    text = replace_block(text, "in-review-line", in_review_line(ogroups))
    text = replace_block(text, "merged-table", table(mgroups, wmap, shipped))
    text = replace_block(text, "review-table", table(ogroups, wmap))
    text = replace_block(text, "stack", stack_table(merged))
    write_if_changed(README, text)
    write_if_changed(SNAPSHOT, json.dumps({"count": len(merged), "open": len(opened)}, indent=2) + "\n")

    print(f"merged={len(merged)} open={len(opened)} orgs={len({p['owner'] for p in merged})} api_calls={_calls[0]}")
    print("changed: " + (", ".join(changed_files) if changed_files else "nothing"))


if __name__ == "__main__":
    main()
