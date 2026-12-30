#!/usr/bin/env python3
"""Sucht Open-Source-Repositories auf GitHub und Modelle/Datasets auf Hugging Face
über die öffentlichen REST-APIs (ohne API-Key) und gibt URLs oder eine Übersicht aus.
"""
import argparse
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

UA = {"User-Agent": "PI-Recherche-Plattform/1.0"}


def suche_github(query: str, n: int = 4):
    url = f"https://api.github.com/search/repositories?q={urllib.parse.quote(query)}&sort=stars&per_page={n}"
    req = urllib.request.Request(url, headers={**UA, "Accept": "application/vnd.github+json"})
    res = []
    for attempt in range(3):
        try:
            data = json.loads(urllib.request.urlopen(req, timeout=15).read().decode("utf-8"))
            for it in data.get("items", [])[:n]:
                res.append({
                    "quelle": "GitHub",
                    "name": it.get("full_name", ""),
                    "stars": it.get("stargazers_count", 0),
                    "desc": (it.get("description") or "")[:200],
                    "url": it.get("html_url", ""),
                })
            break
        except urllib.error.HTTPError as e:
            if e.code in (403, 429) and attempt < 2:
                wait_s = 6 * (attempt + 1)
                print(f"[oss_suche] GitHub HTTP {e.code} bei '{query}', warte {wait_s}s…", file=sys.stderr)
                time.sleep(wait_s)
                continue
            print(f"[oss_suche] GitHub Fehler bei '{query}': {e}", file=sys.stderr)
            break
        except Exception as e:
            print(f"[oss_suche] GitHub Fehler bei '{query}': {e}", file=sys.stderr)
            break
    return res


def suche_huggingface(query: str, n: int = 3):
    res = []
    for kind, ep, prefix in [
        ("HF-Model", "https://huggingface.co/api/models", "https://huggingface.co/"),
        ("HF-Dataset", "https://huggingface.co/api/datasets", "https://huggingface.co/datasets/"),
    ]:
        url = f"{ep}?search={urllib.parse.quote(query)}&limit={n}"
        req = urllib.request.Request(url, headers=UA)
        try:
            items = json.loads(urllib.request.urlopen(req, timeout=15).read().decode("utf-8"))
            for it in items[:n]:
                mid = it.get("id") or it.get("modelId") or ""
                if mid:
                    res.append({
                        "quelle": kind,
                        "name": mid,
                        "stars": it.get("likes", 0),
                        "desc": f"Downloads: {it.get('downloads', 0)}, Tags: {', '.join((it.get('tags') or [])[:4])}",
                        "url": prefix + mid,
                    })
        except Exception:
            pass
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("query")
    ap.add_argument("--n", type=int, default=3)
    ap.add_argument("--urls-only", action="store_true")
    args = ap.parse_args()

    treffer = suche_github(args.query, args.n) + suche_huggingface(args.query, max(1, args.n // 2))
    if args.urls_only:
        print(" ".join(t["url"] for t in treffer if t.get("url")))
    else:
        for t in treffer:
            print(f"[{t['quelle']}] {t['name']} (★{t['stars']}) -> {t['url']} | {t['desc']}")


if __name__ == "__main__":
    main()
