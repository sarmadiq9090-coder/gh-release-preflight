#!/usr/bin/env python3
"""Render complete inspection snapshots as a self-contained, offline HTML report."""
from __future__ import annotations

import argparse
import html
from pathlib import Path
import sys

import gh_release_preflight as p
from gh_release_compare import normalize, snapshots

STYLE = """
:root{color-scheme:light dark;font-family:system-ui,sans-serif;background:Canvas;color:CanvasText}
body{max-width:1080px;margin:auto;padding:clamp(1rem,4vw,3rem);line-height:1.55}
header{border-bottom:1px solid GrayText;padding-bottom:1.5rem}h1,h2,h3{line-height:1.2}
h1{font-size:clamp(1.8rem,5vw,2.8rem);margin:.4rem 0}h2{overflow-wrap:anywhere}
small,.muted{color:GrayText}code{overflow-wrap:anywhere}section{margin-top:2rem}
.summary{display:grid;grid-template-columns:repeat(auto-fit,minmax(110px,1fr));gap:.8rem}
.metric,article{border:1px solid GrayText;border-radius:12px;padding:1rem}
.metric strong{display:block;font-size:1.8rem}
article{margin: .8rem 0}article h3{margin:.4rem 0;overflow-wrap:anywhere}
.status{display:inline-block;font-weight:700;border:1px solid currentColor;border-radius:100px;padding:.12rem .6rem}
.pass{color:#137442}.fail{color:#b42318}.warn{color:#945000}.info{color:#475569}
@media(prefers-color-scheme:dark){.pass{color:#75e3a4}.fail{color:#ff9a90}.warn{color:#ffd17b}.info{color:#c9d5e5}}
details{margin-top:.8rem}pre{white-space:pre-wrap;overflow-wrap:anywhere;font-size:.8rem}
"""


def esc(value) -> str:
    return html.escape(str(value), quote=True)


def render_report(data: object) -> str:
    import json
    if not isinstance(data, dict):
        raise ValueError("Expected a complete JSON inspection report.")
    reports = list(snapshots(data).values()) if "repositories" in data else [data]
    sections = []
    for report in reports:
        checked = normalize(report)
        status = report["result"]
        cards = []
        for check in sorted(report["checks"], key=lambda c: ({"fail": 0, "warn": 1, "info": 2, "pass": 3}[c["status"]], c["id"])):
            if not all(isinstance(check.get(k), str) for k in ("summary", "next_action")) or not isinstance(check.get("evidence"), dict):
                raise ValueError("Snapshot is missing required check details.")
            state = check["status"]
            cards.append(f'<article><span class="status {state}">{state.upper()}</span>'
                         f'<h3>{esc(check["id"].replace("_", " ").title())}</h3>'
                         f'<p>{esc(check["summary"])}</p><p><strong>Next:</strong> {esc(check["next_action"])}</p>'
                         '<details><summary>Technical evidence</summary><pre>'
                         f'{esc(json.dumps(check["evidence"], indent=2, ensure_ascii=True))}</pre></details></article>')
        metrics = ''.join(f'<div class="metric"><small>{s.title()}</small><strong class="{s}">{report["counts"][s]}</strong></div>'
                          for s in ("pass", "fail", "warn", "info"))
        sections.append(f'<section><h2>{esc(checked["repository"])} <span class="status {status}">{status.upper()}</span></h2>'
                        f'<p class="muted">{esc(checked["phase"].title())} · {esc(checked["branch"])} · '
                        f'<code>{esc(checked["head_sha"])}</code></p><div class="summary">{metrics}</div>'
                        f'<h2>Checks</h2>{"".join(cards)}</section>')
    return ('<!doctype html><html lang="en"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width, initial-scale=1">'
            '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'; base-uri \'none\'; form-action \'none\'">'
            '<title>Release preflight report</title><style>'+STYLE+'</style></head><body>'
            '<header><small>GitHub Release Preflight</small><h1>Release readiness</h1>'
            '<p>Point-in-time diagnostic snapshot. A passing report does not authorize publication.</p></header>'
            + ''.join(sections) + '</body></html>')


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("--output", type=Path, required=True, help="Create a new HTML file; existing files are not overwritten.")
    parser.add_argument("--version", action="version", version=p.VERSION)
    args = parser.parse_args(argv)
    try:
        document = render_report(p.load_json_file(args.snapshot, "inspection snapshot", max_bytes=8*1024*1024))
        with args.output.open("x", encoding="utf-8") as file:
            file.write(document)
    except (ValueError, TypeError, AttributeError, OSError) as exc:
        print("Error: " + (str(exc) if isinstance(exc, ValueError) else "Invalid snapshot or unavailable output path."), file=sys.stderr)
        return 2
    print("Offline HTML report created.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
