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
import json
import math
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
NODE_R = 2.6      # standard node radius
HALO_R = 7.5      # soft glow around a highlighted node
STROKE = 1.0      # standard line width


def esc_attr(text: str) -> str:
    return escape(text, {'"': "&quot;"})


def halo_def(t: dict, hid: str = "halo") -> str:
    return (f'<radialGradient id="{hid}"><stop offset="0" stop-color="{t["node"]}" stop-opacity="0.50"/>'
            f'<stop offset="0.45" stop-color="{t["node"]}" stop-opacity="0.16"/>'
            f'<stop offset="1" stop-color="{t["node"]}" stop-opacity="0"/></radialGradient>')


def net_node(x: float, y: float, t: dict, r: float = NODE_R, glow: bool = False, hid: str = "halo") -> str:
    out = f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{HALO_R:.1f}" fill="url(#{hid})"/>' if glow else ""
    return out + f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{r}" fill="{t["node"]}"/>\n'


def net_line(x1: float, y1: float, x2: float, y2: float, t: dict, op: float = 0.4, w: float = STROKE) -> str:
    return (f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" stroke="{t["node"]}" '
            f'stroke-width="{w}" stroke-opacity="{op}" stroke-linecap="round"/>\n')


def org_strip_svg(merged: list[dict], opened: list[dict], t: dict) -> str:
    """Quiet overview: 'Open-source contributions', muted totals, equal tiles joined as a small network."""
    by_org: dict[str, list[dict]] = defaultdict(list)
    for p in merged:
        by_org[p["owner"]].append(p)
    orgs = sorted(by_org, key=org_rank)
    total, n_org, n_open = len(merged), len(orgs), len(opened)
    cols = 3
    rows = max(1, math.ceil(len(orgs) / cols))
    tile_h, gap = 58, 22
    W, top = 880, 76
    H = top + rows * tile_h + (rows - 1) * gap + 24
    col_w = (W - 48 - gap * (cols - 1)) / cols
    dot = "\u00b7"
    s = svg_open(W, H, f"Open-source contributions: {total} merged, {n_open} in review", t)
    s += f'<defs>{halo_def(t)}</defs>\n' + panel(W, H, t)
    s += f'<text x="24" y="42" font-size="18" font-weight="600" fill="{t["text"]}">Open-source contributions</text>\n'
    s += (f'<text x="{W-24}" y="42" font-size="12.5" text-anchor="end" fill="{t["muted"]}">'
          f'{total} merged  {dot}  {n_open} in review  {dot}  {n_org} organizations</text>\n')
    pos = {}
    for i in range(len(orgs)):
        r, c = divmod(i, cols)
        pos[i] = (24 + c * (col_w + gap), top + r * (tile_h + gap))
    for i in range(len(orgs)):  # faint links between neighbouring tiles (drawn first, sit behind tiles)
        x, y = pos[i]
        r, c = divmod(i, cols)
        if c < cols - 1 and i + 1 < len(orgs):
            s += net_line(x + col_w, y + tile_h / 2, x + col_w + gap, y + tile_h / 2, t, 0.45)
        if i + cols < len(orgs):
            s += net_line(x + col_w / 2, y + tile_h, x + col_w / 2, y + tile_h + gap, t, 0.45)
    for i, o in enumerate(orgs):
        x, y = pos[i]
        n_proj = len({p["repo"] for p in by_org[o]})
        cnt = len(by_org[o])
        sub = (f'{cnt} merged pull request{"s" if cnt != 1 else ""}' if n_proj == 1
               else f'{cnt} merged in {n_proj} projects')
        s += f'<rect x="{x:.1f}" y="{y}" width="{col_w:.1f}" height="{tile_h}" rx="8" fill="{t["bg"]}" stroke="{t["border"]}"/>\n'
        s += f'<text x="{x+16:.1f}" y="{y+25}" font-size="14" font-weight="600" fill="{t["text"]}">{escape(org_name(o))}</text>\n'
        s += f'<text x="{x+16:.1f}" y="{y+45}" font-size="12" fill="{t["muted"]}">{sub}</text>\n'
        s += net_node(x + col_w - 16, y + 16, t, glow=True)
    s += "</svg>\n"
    return s


def timeline_svg(merged: list[dict], t: dict) -> str:
    counts: dict[tuple[int, int], int] = defaultdict(int)
    for p in merged:
        d = local_dt(p["closed"])
        counts[(d.year, d.month)] += 1
    start = min(counts)
    now = dt.datetime.now(TZ)
    months, y, m = [], start[0], start[1]
    while (y, m) <= (now.year, now.month):
        months.append((y, m))
        m += 1
        if m == 13:
            y, m = y + 1, 1
    vals = [counts.get(k, 0) for k in months]
    cum = [sum(vals[: i + 1]) for i in range(len(vals))]
    W, H = 880, 262
    cx0, cx1, base, ch = 48, W - 48, 186, 84
    s = svg_open(W, H, "Pull requests merged per month: " + ", ".join(
        f"{dt.date(y, m, 1):%b %Y} {v}" for (y, m), v in zip(months, vals)), t)
    s += (f'<defs><linearGradient id="bar" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="{t["bar_top"]}" stop-opacity="0.60"/>'
          f'<stop offset="1" stop-color="{t["bar_bot"]}" stop-opacity="0.18"/></linearGradient>{halo_def(t)}</defs>\n')
    s += panel(W, H, t)
    s += f'<text x="24" y="34" font-size="11" font-weight="600" letter-spacing="2" fill="{t["accent"]}">OVER TIME</text>\n'
    s += f'<text x="24" y="60" font-size="20" font-weight="700" fill="{t["text"]}">Merged pull requests per month</text>\n'
    s += f'<text x="{W-24}" y="34" font-size="11" text-anchor="end" fill="{t["muted"]}">Projects owned by others only. Cumulative count under each month.</text>\n'
    vmax = max(vals) or 1
    slot = (cx1 - cx0) / len(months)
    bw = min(44, slot * 0.34)
    for gl in (0.5, 1.0):  # faint guides
        gy = base - ch * gl
        s += f'<line x1="{cx0-8}" y1="{gy:.1f}" x2="{cx1+8}" y2="{gy:.1f}" stroke="{t["dim"]}" stroke-dasharray="2 5"/>\n'
    s += f'<line x1="{cx0-8}" y1="{base}" x2="{cx1+8}" y2="{base}" stroke="{t["border"]}"/>\n'
    pts = []
    for i, ((yy, mm), v) in enumerate(zip(months, vals)):
        cx = cx0 + slot * (i + 0.5)
        h = ch * v / vmax
        pts.append((cx, base - h))
        if v:
            s += f'<rect x="{cx-bw/2:.1f}" y="{base-h:.1f}" width="{bw:.1f}" height="{h:.1f}" rx="3" fill="url(#bar)"/>\n'
    path = " ".join(f"{x:.1f},{y:.1f}" for x, y in pts)
    s += (f'<polyline points="{path}" fill="none" stroke="{t["node"]}" stroke-width="{STROKE+0.4}" '
          f'stroke-opacity="0.7" stroke-linejoin="round" stroke-linecap="round"/>\n')
    for i, ((yy, mm), v) in enumerate(zip(months, vals)):
        cx, ny = pts[i]
        last = i == len(months) - 1
        s += net_node(cx, ny, t, r=NODE_R + 0.6, glow=last)
        s += f'<text x="{cx:.1f}" y="{ny-13:.1f}" font-size="14" font-weight="700" text-anchor="middle" fill="{t["accent"] if v else t["muted"]}">{v}</text>\n'
        label = f"{dt.date(yy, mm, 1):%b}" + (" (to date)" if last else "")
        s += f'<text x="{cx:.1f}" y="{base+20}" font-size="12" text-anchor="middle" fill="{t["text"]}">{label}</text>\n'
        s += f'<text x="{cx:.1f}" y="{base+42}" font-size="11" text-anchor="middle" fill="{t["muted"]}">{cum[i]} total</text>\n'
    s += "</svg>\n"
    return s


def card_svg(card, merged_date: str | None, t: dict) -> str:
    repo, num, org, proj, title, body = card
    W, H = 280, 268
    s = svg_open(W, H, f"Case study: {org} {proj} pull request {num}. " + " ".join(title), t)
    s += (f'<defs>{halo_def(t)}<linearGradient id="cf" gradientUnits="userSpaceOnUse" x1="150" y1="0" x2="276" y2="0">'
          f'<stop offset="0" stop-color="{t["node"]}" stop-opacity="0"/><stop offset="1" stop-color="{t["node"]}" stop-opacity="1"/></linearGradient>'
          f'<clipPath id="c"><rect x="0.5" y="0.5" width="{W-1}" height="{H-1}" rx="10"/></clipPath></defs>\n')
    s += panel(W, H, t, rx=10)
    # node-network corner accent, fading toward the left
    pts = [(166, 17), (192, 8), (216, 19), (240, 9), (262, 20)]
    s += '<g clip-path="url(#c)">\n'
    poly = " ".join(f"{x},{y}" for x, y in pts)
    s += f'<polyline points="{poly}" fill="none" stroke="url(#cf)" stroke-width="{STROKE}" stroke-opacity="0.75" stroke-linejoin="round"/>\n'
    s += f'<line x1="216" y1="19" x2="228" y2="2" stroke="url(#cf)" stroke-width="{STROKE}" stroke-opacity="0.6"/>\n'
    for i, (x, y) in enumerate(pts[1:], 1):
        s += net_node(x, y, t, r=NODE_R - 0.4 if i % 2 else NODE_R, glow=(i == 4))
    s += net_node(228, 2, t, r=1.8)
    s += "</g>\n"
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


# Divider layouts: main chain of nodes (the glow travels along it) plus short spurs.
DIVIDERS = {
    1: dict(chain=[(0, 24), (74, 16), (152, 27), (238, 14), (332, 26), (424, 18), (522, 29), (612, 15), (702, 25), (790, 17), (880, 26)],
            spurs=[(3, 262, 5), (4, 354, 38), (6, 500, 39), (7, 640, 5), (8, 724, 37), (9, 812, 6)], dur=8),
    2: dict(chain=[(0, 20), (88, 28), (170, 15), (262, 26), (356, 17), (446, 28), (540, 14), (634, 26), (722, 16), (806, 27), (880, 19)],
            spurs=[(2, 192, 5), (3, 284, 38), (5, 468, 38), (6, 562, 5), (8, 744, 6), (9, 828, 38)], dur=10),
}


def divider_svg(t: dict, variant: int) -> str:
    """Full-width node-network divider, fading at both edges, with one slow, soft glow travelling along it."""
    d = DIVIDERS[variant]
    chain, spurs, dur = d["chain"], d["spurs"], d["dur"]
    W, H = 880, 44
    path = "M" + " L".join(f"{x},{y}" for x, y in chain)
    s = svg_open(W, H, "Divider", t).replace('role="img" aria-label="Divider"', 'role="presentation" aria-hidden="true"')
    s += (f'<defs>{halo_def(t)}'
          f'<linearGradient id="fade" x1="0" x2="1" y1="0" y2="0"><stop offset="0" stop-color="#fff" stop-opacity="0"/>'
          f'<stop offset="0.16" stop-color="#fff" stop-opacity="1"/><stop offset="0.84" stop-color="#fff" stop-opacity="1"/>'
          f'<stop offset="1" stop-color="#fff" stop-opacity="0"/></linearGradient>'
          f'<mask id="m"><rect width="{W}" height="{H}" fill="url(#fade)"/></mask>'
          f'<radialGradient id="glow"><stop offset="0" stop-color="{t["node"]}" stop-opacity="0.85"/>'
          f'<stop offset="0.4" stop-color="{t["node"]}" stop-opacity="0.28"/><stop offset="1" stop-color="{t["node"]}" stop-opacity="0"/></radialGradient></defs>\n')
    s += '<g mask="url(#m)">\n'
    s += f'<path d="{path}" fill="none" stroke="{t["node"]}" stroke-width="{STROKE}" stroke-opacity="0.42" stroke-linejoin="round"/>\n'
    for idx, sx, sy in spurs:
        cx, cy = chain[idx]
        s += net_line(cx, cy, sx, sy, t, 0.32)
    for x, y in chain[1:-1]:
        s += net_node(x, y, t)
    for _, sx, sy in spurs:
        s += net_node(sx, sy, t, r=1.8)
    # soft travelling glow: slow loop, low opacity, fades in and out so it never pops
    s += (f'<circle r="10" fill="url(#glow)" opacity="0">'
          f'<animateMotion dur="{dur}s" repeatCount="indefinite" path="{path}" calcMode="linear"/>'
          f'<animate attributeName="opacity" values="0;0.7;0.7;0" keyTimes="0;0.15;0.85;1" dur="{dur}s" repeatCount="indefinite"/></circle>\n')
    s += "</g>\n</svg>\n"
    return s


def section_svg(t: dict) -> str:
    """Small accent placed above each section heading: a node-and-line that fades out to the right."""
    W, H = 880, 16
    s = svg_open(W, H, "Section accent", t).replace('role="img" aria-label="Section accent"', 'role="presentation" aria-hidden="true"')
    s += (f'<defs>{halo_def(t)}<linearGradient id="sf" gradientUnits="userSpaceOnUse" x1="0" y1="0" x2="520" y2="0">'
          f'<stop offset="0" stop-color="{t["node"]}" stop-opacity="1"/><stop offset="1" stop-color="{t["node"]}" stop-opacity="0"/></linearGradient></defs>\n')
    pts = [(5, 9), (58, 5), (118, 11), (196, 6), (290, 10), (400, 7)]
    poly = " ".join(f"{x},{y}" for x, y in pts)
    s += f'<polyline points="{poly}" fill="none" stroke="url(#sf)" stroke-width="{STROKE}" stroke-opacity="0.8" stroke-linejoin="round"/>\n'
    s += net_node(*pts[0], t, r=NODE_R + 0.4, glow=True)
    for x, y in pts[1:4]:
        s += net_node(x, y, t, r=1.9)
    s += "</svg>\n"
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

    for tn, t in THEMES.items():
        write_if_changed(ASSETS / f"org-strip-{tn}.svg", org_strip_svg(merged, opened, t))
        write_if_changed(ASSETS / f"timeline-{tn}.svg", timeline_svg(merged, t))
        write_if_changed(ASSETS / f"net-1-{tn}.svg", divider_svg(t, 1))
        write_if_changed(ASSETS / f"net-2-{tn}.svg", divider_svg(t, 2))
        write_if_changed(ASSETS / f"section-{tn}.svg", section_svg(t))
        for card in CARDS:
            hit = next((p for p in merged if p["repo"].lower() == card[0].lower() and p["number"] == card[1]), None)
            date = f"Merged {local_dt(hit['closed']):%b} {local_dt(hit['closed']).day}, {local_dt(hit['closed']).year}" if hit else None
            slug = f"{card[0].split('/')[1].lower()}-{card[1]}"
            write_if_changed(ASSETS / f"card-{slug}-{tn}.svg", card_svg(card, date, t))

    text = README.read_text()
    text = replace_block(text, "in-review-line", in_review_line(ogroups))
    shipped = shipped_in(merged)
    text = replace_block(text, "merged-table", table(mgroups, wmap, shipped))
    text = replace_block(text, "review-table", table(ogroups, wmap))
    text = replace_block(text, "stack", stack_table(merged))
    write_if_changed(README, text)
    write_if_changed(SNAPSHOT, json.dumps({"count": len(merged), "open": len(opened)}, indent=2) + "\n")

    print(f"merged={len(merged)} open={len(opened)} orgs={len({p['owner'] for p in merged})} api_calls={_calls[0]}")
    print("changed: " + (", ".join(changed_files) if changed_files else "nothing"))


if __name__ == "__main__":
    main()
