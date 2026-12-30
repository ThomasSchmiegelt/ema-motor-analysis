"""Read-only Brücke vom EMA-Tool zur E-Maschinen-Wissensdatenbank (`hermes/ema_recherche`).

Strikte Trennung:
- `artikel.sqlite` (FTS5/BM25) und `wissensgraph.sqlite` (Knoten, Kanten, Aussagen,
  `maschinen_referenzen`, `werkstoffe`) werden **ausschließlich read-only** (`?mode=ro`)
  gelesen — jede Antwort trägt die Marke `FREMDTEXT / REFERENZ`.
- Eine Zahl darf nur mit Quelle + wörtlichem Zitat über `uebernimm_referenz()`
  in `rechnungen.db -> referenzwerte` übernommen werden (niemals in `kennwerte`).
"""

from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path
from typing import Any

RECHERCHE_ROOT = os.environ.get(
    "EMA_RECHERCHE_DIR", "/home/cae/cae_projekte/hermes/ema_recherche"
)
ART_DB = os.path.join(RECHERCHE_ROOT, "artikel.sqlite")
WG_DB = os.path.join(RECHERCHE_ROOT, "wissensgraph.sqlite")


def _ro(path: str) -> sqlite3.Connection:
    if not os.path.isfile(path):
        raise FileNotFoundError(f"Wissensdatenbank nicht gefunden: {path}")
    con = sqlite3.connect(Path(path).as_uri() + "?mode=ro", uri=True, timeout=10.0)
    con.row_factory = sqlite3.Row
    return con


def status() -> dict[str, Any]:
    out: dict[str, Any] = {"root": RECHERCHE_ROOT, "artikel_db": os.path.isfile(ART_DB), "wissensgraph_db": os.path.isfile(WG_DB)}
    if out["artikel_db"]:
        with _ro(ART_DB) as c:
            out["articles"] = c.execute("SELECT COUNT(*) FROM articles").fetchone()[0]
    if out["wissensgraph_db"]:
        with _ro(WG_DB) as c:
            for tbl in ("schwerpunkte", "knoten", "kanten", "aussagen", "maschinen_referenzen", "werkstoffe"):
                try:
                    out[tbl] = c.execute(f"SELECT COUNT(*) FROM {tbl}").fetchone()[0]
                except sqlite3.Error:
                    out[tbl] = 0
    return out


def suche(query: str, limit: int = 8) -> list[dict[str, Any]]:
    """BM25-Volltextsuche in `artikel.sqlite` (FTS5). Liefert markierten Fremdtext."""
    q = (query or "").strip()
    if not q:
        return []
    safe_q = " OR ".join(f'"{tok}"' for tok in q.replace('"', " ").split() if tok)
    with _ro(ART_DB) as c:
        rows = c.execute(
            """
            SELECT a.doi, a.titel, a.journal, a.jahr, a.url,
                   snippet(articles_fts, 2, '[', ']', ' … ', 28) AS auszug,
                   bm25(articles_fts) AS score
            FROM articles_fts
            JOIN articles a ON a.rowid = articles_fts.rowid
            WHERE articles_fts MATCH ?
            ORDER BY score
            LIMIT ?
            """,
            (safe_q, max(1, min(30, int(limit)))),
        ).fetchall()
    return [
        {
            "hinweis": "FREMDTEXT / REFERENZ (keine gerechnete EMA-Zahl)",
            "doi": r["doi"],
            "titel": r["titel"],
            "journal": r["journal"],
            "jahr": r["jahr"],
            "url": r["url"],
            "auszug": r["auszug"],
            "bm25": round(float(r["score"]), 3),
        }
        for r in rows
    ]


def werkstoffe(kategorie: str | None = None, min_temp_c: float | None = None) -> list[dict[str, Any]]:
    sql = "SELECT * FROM werkstoffe WHERE 1=1"
    args: list[Any] = []
    if kategorie:
        sql += " AND lower(kategorie) = lower(?)"
        args.append(kategorie)
    if min_temp_c is not None:
        sql += " AND (t_max_c IS NULL OR t_max_c >= ?)"
        args.append(float(min_temp_c))
    sql += " ORDER BY kategorie, name"
    with _ro(WG_DB) as c:
        return [dict(r) for r in c.execute(sql, args).fetchall()]


def maschinen(typ: str | None = None, min_kw: float | None = None, max_rpm: float | None = None) -> list[dict[str, Any]]:
    sql = "SELECT * FROM maschinen_referenzen WHERE 1=1"
    args: list[Any] = []
    if typ:
        sql += " AND lower(typ) = lower(?)"
        args.append(typ)
    if min_kw is not None:
        sql += " AND p_kw >= ?"
        args.append(float(min_kw))
    if max_rpm is not None:
        sql += " AND n_max <= ?"
        args.append(float(max_rpm))
    sql += " ORDER BY p_kw DESC, name"
    with _ro(WG_DB) as c:
        return [dict(r) for r in c.execute(sql, args).fetchall()]


def aussagen(begriff: str = "", schwerpunkt: str | None = None, limit: int = 15) -> list[dict[str, Any]]:
    sql = "SELECT * FROM aussagen WHERE 1=1"
    args: list[Any] = []
    if schwerpunkt:
        sql += " AND schwerpunkt = ?"
        args.append(schwerpunkt)
    if begriff:
        sql += " AND (text LIKE ? OR zitat LIKE ?)"
        args.extend([f"%{begriff}%", f"%{begriff}%"])
    sql += " ORDER BY verifiziert DESC, id DESC LIMIT ?"
    args.append(max(1, min(50, int(limit))))
    with _ro(WG_DB) as c:
        return [dict(r) for r in c.execute(sql, args).fetchall()]


def graph_kontext(begriff: str, limit: int = 16) -> dict[str, Any]:
    """Findet Knoten zu einem Suchbegriff inkl. Nachbarn (1 Hop)."""
    pat = f"%{begriff}%"
    with _ro(WG_DB) as c:
        hits = c.execute(
            "SELECT id, typ, label, titel, meta FROM knoten WHERE label LIKE ? OR titel LIKE ? OR id LIKE ? LIMIT 10",
            (pat, pat, pat),
        ).fetchall()
        ids = [r["id"] for r in hits]
        nachbarn: list[dict[str, Any]] = []
        if ids:
            ph = ",".join("?" for _ in ids)
            rows = c.execute(
                f"""
                SELECT DISTINCT k.id, k.typ, k.label, k.titel, e.typ AS kante
                FROM kanten e
                JOIN knoten k ON (k.id = e.zu AND e.von IN ({ph})) OR (k.id = e.von AND e.zu IN ({ph}))
                LIMIT ?
                """,
                (*ids, *ids, max(1, min(50, int(limit)))),
            ).fetchall()
            nachbarn = [dict(r) for r in rows]
        return {
            "treffer": [
                {"id": r["id"], "typ": r["typ"], "label": r["label"], "titel": r["titel"],
                 "meta": json.loads(r["meta"] or "{}")}
                for r in hits
            ],
            "nachbarn": nachbarn,
        }


def uebernimm_referenz(
    groesse: str,
    wert: Any,
    einheit: str,
    zitat: str,
    quelle_url: str,
    projekt_id: str | None = None,
    notiz: str = "aus ema_recherche übernommen",
) -> int:
    """Übernimmt einen explizit geprüften Wert in `rechnungen.db -> referenzwerte`."""
    import ema_db

    with ema_db.oeffne() as conn:
        return ema_db.referenz_hinzufuegen(
            conn,
            groesse=groesse,
            wert=wert,
            einheit=einheit,
            zitat=zitat,
            quelle_url=quelle_url,
            projekt_id=projekt_id,
            notiz=notiz,
        )
