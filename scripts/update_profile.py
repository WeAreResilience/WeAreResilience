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
    "light": dict(bg="#f3f9fa", panel="#ffffff", border="#c9dde1", text="#17262b", muted="#566c73", body="#33484f",
                  accent="#0a7f90", accent2="#12a5b8", bar_top="#12a5b8", bar_bot="#0a7f90", dim="#d5e6e9"),
    "dark": dict(bg="#0c1719", panel="#101f22", border="#1f3b41", text="#e8f1f3", muted="#8fa8ae", body="#b9cdd2",
                 accent="#35c6d8", accent2="#1b97a8", bar_top="#35c6d8", bar_bot="#16808f", dim="#183238"),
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


def org_strip_svg(merged: list[dict], opened: list[dict], t: dict) -> str:
    """Quiet overview: the label 'Open-source contributions', small muted totals, equal tiles per organization."""
    by_org: dict[str, list[dict]] = defaultdict(list)
    for p in merged:
        by_org[p["owner"]].append(p)
    orgs = sorted(by_org, key=org_rank)
    total, n_org, n_open = len(merged), len(orgs), len(opened)
    cols = 3
    rows = max(1, math.ceil(len(orgs) / cols))
    tile_h, gap = 58, 10
    W, top = 880, 76
    H = top + rows * tile_h + (rows - 1) * gap + 22
    col_w = (W - 48 - gap * (cols - 1)) / cols
    dot = "\u00b7"
    s = svg_open(W, H, f"Open-source contributions: {total} merged, {n_open} in review", t)
    s += panel(W, H, t)
    s += f'<text x="24" y="42" font-size="18" font-weight="600" fill="{t["text"]}">Open-source contributions</text>\n'
    totals = f"{total} merged  {dot}  {n_open} in review  {dot}  {n_org} organizations"
    s += f'<text x="{W-24}" y="42" font-size="12.5" text-anchor="end" fill="{t["muted"]}">{totals}</text>\n'
    for i, o in enumerate(orgs):
        r, c = divmod(i, cols)
        x = 24 + c * (col_w + gap)
        y = top + r * (tile_h + gap)
        n_proj = len({p["repo"] for p in by_org[o]})
        s += f'<rect x="{x:.1f}" y="{y}" width="{col_w:.1f}" height="{tile_h}" rx="8" fill="{t["bg"]}" stroke="{t["border"]}"/>\n'
        s += f'<text x="{x+16:.1f}" y="{y+25}" font-size="14" font-weight="600" fill="{t["text"]}">{escape(org_name(o))}</text>\n'
        cnt = len(by_org[o])
        sub = (f'{cnt} merged pull request{"s" if cnt != 1 else ""}' if n_proj == 1
               else f'{cnt} merged in {n_proj} projects')
        s += f'<text x="{x+16:.1f}" y="{y+45}" font-size="12" fill="{t["muted"]}">{sub}</text>\n'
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
    s += f'<defs><linearGradient id="bar" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="{t["bar_top"]}"/><stop offset="1" stop-color="{t["bar_bot"]}"/></linearGradient></defs>\n'
    s += panel(W, H, t)
    s += f'<text x="24" y="34" font-size="11" font-weight="600" letter-spacing="2" fill="{t["accent"]}">OVER TIME</text>\n'
    s += f'<text x="24" y="60" font-size="20" font-weight="700" fill="{t["text"]}">Merged pull requests per month</text>\n'
    vmax = max(vals) or 1
    slot = (cx1 - cx0) / len(months)
    bw = min(64, slot * 0.5)
    for gl in (0.5, 1.0):  # faint guides
        gy = base - ch * gl
        s += f'<line x1="{cx0-8}" y1="{gy:.1f}" x2="{cx1+8}" y2="{gy:.1f}" stroke="{t["dim"]}" stroke-dasharray="2 5"/>\n'
    s += f'<line x1="{cx0-8}" y1="{base}" x2="{cx1+8}" y2="{base}" stroke="{t["border"]}"/>\n'
    for i, ((yy, mm), v) in enumerate(zip(months, vals)):
        cx = cx0 + slot * (i + 0.5)
        h = ch * v / vmax
        if v:
            s += f'<rect x="{cx-bw/2:.1f}" y="{base-h:.1f}" width="{bw:.1f}" height="{h:.1f}" rx="4" fill="url(#bar)"/>\n'
        s += f'<text x="{cx:.1f}" y="{base-h-8:.1f}" font-size="14" font-weight="700" text-anchor="middle" fill="{t["accent"] if v else t["muted"]}">{v}</text>\n'
        is_cur = (yy, mm) == (now.year, now.month)
        label = f"{dt.date(yy, mm, 1):%b}" + (" (to date)" if is_cur else "")
        s += f'<text x="{cx:.1f}" y="{base+20}" font-size="12" text-anchor="middle" fill="{t["text"]}">{label}</text>\n'
        s += f'<text x="{cx:.1f}" y="{base+42}" font-size="11" text-anchor="middle" fill="{t["muted"]}">{cum[i]} total</text>\n'
    s += f'<text x="{W-24}" y="34" font-size="11" text-anchor="end" fill="{t["muted"]}">Projects owned by others only. Cumulative count under each month.</text>\n'
    s += "</svg>\n"
    return s


def wrap_card_text(lines: list[str]) -> list[str]:
    return lines


def card_svg(card, merged_date: str | None, t: dict) -> str:
    repo, num, org, proj, title, body = card
    W, H = 280, 262
    s = svg_open(W, H, f"Case study: {org} {proj} pull request {num}. " + " ".join(title), t)
    s += panel(W, H, t, rx=10)
    s += f'<clipPath id="c"><rect x="0.5" y="0.5" width="{W-1}" height="{H-1}" rx="10"/></clipPath>\n'
    s += f'<rect x="0" y="0" width="{W}" height="4" fill="{t["accent"]}" opacity="0.9" clip-path="url(#c)"/>\n'
    s += f'<text x="20" y="32" font-size="10" font-weight="700" letter-spacing="0.9" fill="{t["accent"]}">{escape(org.upper())}  /  {escape(proj.upper())}</text>\n'
    s += f'<text x="{W-20}" y="32" font-size="11" font-weight="600" text-anchor="end" fill="{t["muted"]}">#{num}</text>\n'
    y = 62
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
        s += f'<rect x="20" y="{fy-14}" width="{16+len(merged_date)*6.1+14:.0f}" height="20" rx="10" fill="none" stroke="{t["accent2"]}"/>\n'
        s += f'<text x="{20+ (16+len(merged_date)*6.1+14)/2:.0f}" y="{fy}" font-size="11" font-weight="600" text-anchor="middle" fill="{t["accent"]}">{escape(merged_date)}</text>\n'
    s += f'<text x="{W-20}" y="{fy}" font-size="11.5" font-weight="600" text-anchor="end" fill="{t["text"]}">Case study  &#8594;</text>\n'
    s += "</svg>\n"
    return s


def pulse_svg(t: dict, variant: int) -> str:
    """Thin pulse-waveform divider: flat line, one Gaussian pulse, one square pulse."""
    W, H, mid = 880, 30, 17
    g = lambda x0: f"C{x0+16},{mid} {x0+22},{mid-13} {x0+40},{mid-13} S{x0+64},{mid} {x0+80},{mid}"
    if variant == 1:
        d = f"M0,{mid} H300 {g(300)} H520 V{mid-11} H556 V{mid} H880"
    else:
        d = f"M0,{mid} H250 V{mid-11} H282 V{mid} H470 {g(470)} H880"
    s = svg_open(W, H, "Divider", t).replace('role="img" aria-label="Divider"', 'role="presentation" aria-hidden="true"')
    s += (f'<defs><linearGradient id="f" x1="0" x2="1" y1="0" y2="0"><stop offset="0" stop-color="{t["accent"]}" stop-opacity="0"/>'
          f'<stop offset="0.3" stop-color="{t["accent"]}" stop-opacity="0.9"/><stop offset="0.7" stop-color="{t["accent"]}" stop-opacity="0.9"/>'
          f'<stop offset="1" stop-color="{t["accent"]}" stop-opacity="0"/></linearGradient></defs>\n')
    s += f'<path d="{d}" fill="none" stroke="url(#f)" stroke-width="1.6" stroke-linejoin="round"/>\n</svg>\n'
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
        write_if_changed(ASSETS / f"pulse-1-{tn}.svg", pulse_svg(t, 1))
        write_if_changed(ASSETS / f"pulse-2-{tn}.svg", pulse_svg(t, 2))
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
