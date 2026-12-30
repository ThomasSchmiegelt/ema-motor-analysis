#!/usr/bin/env python3
"""arxiv_suche.py -- Sucht arXiv-Preprints ueber export.arxiv.org/api/query.

Verwendung:
    python3 arxiv_suche.py "data center fuel cell battery renewable" --n 5
    python3 arxiv_suche.py "data center CCHP microgrid" --n 4 --urls-only
"""
import argparse
import sys
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

ATOM = "{http://www.w3.org/2005/Atom}"


def suche_arxiv(query: str, max_results: int = 5):
    params = urllib.parse.urlencode({
        "search_query": f"all:{query}",
        "start": 0,
        "max_results": max_results,
        "sortBy": "relevance",
        "sortOrder": "descending",
    })
    url = f"https://export.arxiv.org/api/query?{params}"
    req = urllib.request.Request(url, headers={"User-Agent": "pi-tiefenrecherche/1.0"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        xml_data = resp.read()
    root = ET.fromstring(xml_data)
    treffer = []
    for entry in root.findall(f"{ATOM}entry"):
        raw_id = entry.findtext(f"{ATOM}id", "").strip()
        arxiv_id = raw_id.rsplit("/abs/", 1)[-1]
        # Version (z. B. v1) bleibt oder kann direkt als /pdf/<id> genutzt werden
        pdf_url = f"https://arxiv.org/pdf/{arxiv_id}"
        titel = " ".join(entry.findtext(f"{ATOM}title", "").split())
        published = entry.findtext(f"{ATOM}published", "")[:10]
        treffer.append((arxiv_id, published, titel, pdf_url))
    return treffer


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("query", help="Suchbegriffe (englisch)")
    ap.add_argument("--n", type=int, default=4, help="Anzahl Treffer (Standard: 4)")
    ap.add_argument("--urls-only", action="store_true", help="Nur PDF-URLs (leerzeichengetrennt) ausgeben")
    args = ap.parse_args()

    try:
        treffer = suche_arxiv(args.query, args.n)
    except Exception as e:
        print(f"FEHLER arxiv_suche: {e}", file=sys.stderr)
        sys.exit(1)

    if args.urls_only:
        print(" ".join(t[3] for t in treffer))
    else:
        for aid, pub, titel, pdf in treffer:
            print(f"{aid}\t{pub}\t{pdf}\t{titel}")


if __name__ == "__main__":
    main()
