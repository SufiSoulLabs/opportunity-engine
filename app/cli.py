"""CLI: python -m app.cli <url> [--focus TERM] [--max N] [--json out.json]"""
from __future__ import annotations

import argparse
import asyncio
import json

from .pipeline import run


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("url")
    ap.add_argument("--focus")
    ap.add_argument("--max", type=int)
    ap.add_argument("--json")
    a = ap.parse_args()
    res = asyncio.run(run(a.url, a.focus, a.max, lambda m: print("·", m)))
    print(f"\n{res['label']}: {res['n_listings']} listings → {res['n_niches']} niches → {res['n_passed']} pass gates\n")
    for n in res["ranked"][:10]:
        m, e = n["metrics"], n["ev"]
        mom = f"{m['momentum']:.2f}" if m["momentum"] else "  — "
        print(f"#{e['rank']:<2} {n['label'][:42]:<42} demand {m['demand']:>11,.0f}  undsv {m['underserved_share']:.0%}"
              f"  mom {mom}  MRR P25/P50/P90 ${e['mrr_p25']:,.0f}/${e['mrr_p50']:,.0f}/${e['mrr_p90']:,.0f}"
              f"  top3 {e['top_k_stability']:.0%}  risk {m['platform_risk']}")
    print(f"\nKilled ({len(res['killed'])}), largest:")
    for n in res["killed"][:6]:
        print(f"  ✗ {n['label'][:42]:<42} {n['gates_failed'][0]}")
    for n in res["top"][:2]:
        print(f"\n== {n['label']} ==\n  wedge: {n['playbook']['wedge']}\n  gaps: {n['structural_gaps']}")
        for t in (n["unmet_needs"] or {}).get("themes", [])[:3]:
            print(f"  theme {t['theme']} {t['share']:.0%}: {t['quotes'][:1]}")
    if a.json:
        with open(a.json, "w") as f:
            json.dump(res, f, indent=1, default=str)


if __name__ == "__main__":
    main()
