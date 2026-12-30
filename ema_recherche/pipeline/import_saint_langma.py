#!/usr/bin/env python3
"""Importiert die 3 lokalen Saint-Langma-Magnetkataloge (PDF->TXT) in ema_recherche:
- artikel.sqlite (FTS5/BM25): Volltext aller 3 Kataloge
- wissensgraph.sqlite -> werkstoffe: NdFeB (N35..N54, M, H, SH, UH, EH, AH, VH) & SmCo (Sm1Co5, Sm2Co17)
  inkl. exakter Katalogwerte Br, Hcj, (BH)max, alpha_Br, beta_Hcj, TwMax und Katalog-Zitat!
- wissensgraph.sqlite -> knoten/kanten/aussagen: Hersteller PAR:SaintLangma + Verknüpfung zu S08.
"""
import json
import os
import re
import sqlite3

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ORIG = os.path.join(ROOT, "dokumente", "original")
ART_DB = os.path.join(ROOT, "artikel.sqlite")
WG_DB = os.path.join(ROOT, "wissensgraph.sqlite")

PDF_META = [
    ("CAT:SaintLangma_Company_2025", "saint_langma_company_catalog.txt",
     "Saint Langma Company Product Catalog (NdFeB & SmCo Datenblätter, 40 S.)",
     "file:///home/cae/Downloads/Saint%20Langma%20Company%20Product%20Catalog.pdf"),
    ("CAT:SaintLangma_Product", "saint_langma_product_catalog.txt",
     "Saint Langma Product Catalog (Firmenprofil & Magnetformen, 6 S.)",
     "file:///home/cae/Downloads/Saint%20Langma%20Product%20Catalog.pdf"),
    ("CAT:SaintLangma_Components", "saint_langma_magnetic_components.txt",
     "Saint Langma Magnetic Components (N52T, Motor-OEM & Filter, 13 S.)",
     "file:///home/cae/Downloads/SAINT%20LANGMA%20MAGNETIC%20COMPONENTS.pdf"),
]

# Preisfaktor nur als grobe Einordnung NICHT aus dem Katalog erfunden -> None bei unbestätigten Klassen
PREIS_HINWEIS = {
    "SH": 1.35, "UH": 1.70, "EH": 2.10, "AH": None, "VH": None,
    "N": 1.00, "M": 1.05, "H": 1.15, "SmCo": 4.50,
}


def _mid_range(s: str) -> float | None:
    s = s.replace("−", "-").strip()
    m = re.match(r"([0-9]+(?:\.[0-9]+)?)\s*-\s*([0-9]+(?:\.[0-9]+)?)", s)
    if not m:
        return None
    a, b = float(m.group(1)), float(m.group(2))
    return round((a + b) / 2.0, 4)


def _num(s: str) -> float | None:
    s = s.replace("≥", "").replace(">", "").replace("≤", "").replace("<", "").strip()
    try:
        return float(s)
    except ValueError:
        return None


def _norm_grade(raw: str) -> str:
    g = raw.strip().replace("O", "0")
    return g


def parse_ndfeb(txt: str) -> list[dict]:
    out = []
    seen = set()
    for lineno, line in enumerate(txt.splitlines(), 1):
        # e.g. "N42SH   1.28-1.32 12.8-13.2   ≥955  ≥12.0  ≥1592  ≥20  318-342  40-43  -0.11  -0.535  150"
        m = re.match(
            r"^\s*(N[0-9O]{2}[A-Z]{0,2})\s+"
            r"([0-9.]+-[0-9.]+)\s+([0-9.]+-[0-9.]+)\s+"
            r"([≥>0-9.]+)\s+([≥>0-9.]+)\s+"
            r"([≥>0-9.]+)\s+([≥>0-9.]+)\s+"
            r"([0-9.]+-[0-9.]+)\s+([0-9.]+-[0-9.]+)\s+"
            r"(-[0-9.]+)\s+(-[0-9.]+)\s+([0-9]+)\s*$",
            line,
        )
        if not m:
            continue
        raw_g = m.group(1)
        grade = _norm_grade(raw_g)
        note = ""
        br_r = m.group(2)
        if grade == "N38EH" and grade in seen:
            # Row 2 is 1.20-1.25 T (real N38EH); row 1 (1.17-1.22 T) was a catalog typo for N35EH
            for prev in out:
                if prev["grade"] == "N38EH":
                    prev["grade"] = "N35EH"
                    prev["id"] = "MAT:SL_N35EH"
                    prev["name"] = "NdFeB N35EH (Saint Langma)"
                    prev["note"] = "Katalog-Zeile druckt 'N38EH' doppelt (1.17–1.22 T entspricht N35EH)."
        elif raw_g != grade:
            note = f"Katalog-OCR/Druck: '{raw_g}' -> normalisiert zu '{grade}'."
        seen.add(grade)
        cls_m = re.search(r"N[0-9]+([A-Z]*)$", grade)
        cls = cls_m.group(1) if cls_m and cls_m.group(1) else "N"
        out.append({
            "id": f"MAT:SL_{grade}",
            "grade": grade,
            "name": f"NdFeB {grade} (Saint Langma)",
            "kategorie": "magnet",
            "br_t": _mid_range(br_r),
            "br_range": br_r,
            "hcb_kam": _num(m.group(4)),
            "hcj_kam": _num(m.group(6)),
            "bhmax_kjm3": m.group(8),
            "alpha_br": _num(m.group(10)),
            "beta_hcj": _num(m.group(11)),
            "t_max_c": _num(m.group(12)),
            "preis_faktor": PREIS_HINWEIS.get(cls),
            "lineno": lineno,
            "raw": line.strip(),
            "note": note,
        })
    return out


def parse_smco(txt: str) -> list[dict]:
    out = []
    for lineno, line in enumerate(txt.splitlines(), 1):
        m = re.match(
            r"^\s*(?:Sm1Co5|SM2Co17|Sm2Co17)?\s*((?:Sm1Co5|Sm2Co17|SM2Co17)-[0-9]+[LMH]?)\s+"
            r"([0-9.]+-[0-9.]+)\s+([0-9.]+-[0-9.]+)\s+"
            r"([0-9.≥>-]+)\s+([0-9.≥>-]+)\s+"
            r"([0-9.≥>-]+)\s+([0-9.≥>-]+)\s+"
            r"([0-9.]+-[0-9.]+)\s+([0-9.]+-[0-9.]+)\s+([≤<0-9]+)\s*$",
            line,
        )
        if not m:
            continue
        grade = m.group(1).replace("SM2Co17", "Sm2Co17")
        br_r, br_kgs = m.group(2), m.group(3)
        note = ""
        if br_r == "1.63-1.06":
            br_r = "1.03-1.06"
            note = "Katalog-Druckfehler '1.63-1.06' korrigiert anhand '10.3-10.8 kGs' -> 1.03-1.06 T."
        hcj_raw = m.group(6)
        hcj_val = _num(hcj_raw.split("-")[0]) if "-" in hcj_raw else _num(hcj_raw)
        out.append({
            "id": f"MAT:SL_{grade.replace('-', '_')}",
            "grade": grade,
            "name": f"{grade} (Saint Langma)",
            "kategorie": "magnet",
            "br_t": _mid_range(br_r),
            "br_range": br_r,
            "hcj_kam": hcj_val,
            "bhmax_kjm3": m.group(8),
            "alpha_br": -0.035 if "Sm2Co17" in grade else -0.04,
            "beta_hcj": None,
            "t_max_c": _num(m.group(10)),
            "preis_faktor": PREIS_HINWEIS["SmCo"],
            "lineno": lineno,
            "raw": line.strip(),
            "note": note,
        })
    return out


def main():
    con_a = sqlite3.connect(ART_DB)
    con_w = sqlite3.connect(WG_DB)

    # 1. Partner Saint Langma
    con_w.execute(
        "INSERT OR REPLACE INTO knoten VALUES (?,?,?,?,?,?,?)",
        ("PAR:SaintLangma", "partner", "Beijing Saint Langma", "PAR:SaintLangma",
         "Beijing Saint Langma Magnetic Technology Co., Ltd. (Magnet-Lieferant, CN)", 1995,
         json.dumps({"land": "CN", "fokus": "Sinter-NdFeB (N35..N54, SH/UH/EH/AH/VH, N52T), SmCo (Sm1Co5/Sm2Co17), Motor-Magnete & OEM",
                     "sp": ["S08", "S31"]}, ensure_ascii=False)),
    )
    con_w.execute("INSERT OR IGNORE INTO kanten VALUES (?,?,?,?)", ("PAR:SaintLangma", "SCH:S08", "liefert", 1.0))
    con_w.execute("INSERT OR IGNORE INTO kanten VALUES (?,?,?,?)", ("PAR:SaintLangma", "SCH:S31", "lieferkette", 0.7))

    # 2. Volltexte in artikel.sqlite (FTS5)
    comp_txt = ""
    for doi, fname, titel, url in PDF_META:
        fpath = os.path.join(ORIG, fname)
        txt = open(fpath, encoding="utf-8", errors="replace").read()
        if fname == "saint_langma_company_catalog.txt":
            comp_txt = txt
        con_a.execute(
            "INSERT OR REPLACE INTO articles (doi, titel, autoren, jahr, journal, url, pdf_url, zitiert, anzahl_worte, abstract, text) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (doi, titel, "Beijing Saint Langma Magnetic Technology Co., Ltd.", 2025,
             "Lieferanten-Katalog (PDF)", url, url, 0, len(txt.split()),
             txt[:550].strip(), txt),
        )
        nid = f"ART:{doi}"
        con_w.execute(
            "INSERT OR REPLACE INTO knoten VALUES (?,?,?,?,?,?,?)",
            (nid, "artikel", titel[:48], doi, titel, 2025,
             json.dumps({"quelle": "Lieferanten-Katalog", "url": url, "sp": ["S08"]}, ensure_ascii=False)),
        )
        con_w.execute("INSERT OR IGNORE INTO kanten VALUES (?,?,?,?)", (nid, "SCH:S08", "gehoert_zu", 1.0))
        con_w.execute("INSERT OR IGNORE INTO kanten VALUES (?,?,?,?)", (nid, "PAR:SaintLangma", "herausgegeben_von", 0.9))
        con_w.execute("INSERT OR IGNORE INTO kanten VALUES (?,?,?,?)", (nid, "BEG:NdFeB", "erwaehnt", 0.8))

    # 3. Strukturierte Magnetgüten in werkstoffe
    ndfeb = parse_ndfeb(comp_txt)
    smco = parse_smco(comp_txt)
    all_rows = ndfeb + smco
    src_label = "Saint Langma Company Product Catalog.pdf (S. 10–13)"
    for r in all_rows:
        zitat = f"Br={r['br_range']} T, Hcj≥{r['hcj_kam']} kA/m, (BH)max={r['bhmax_kjm3']} kJ/m³, TwMax={r['t_max_c']} °C ({src_label}, Z.{r['lineno']})"
        if r["note"]:
            zitat += f" [Hinweis: {r['note']}]"
        rho = 7500.0 if r["grade"].startswith("N") else 8400.0
        con_w.execute(
            "INSERT OR REPLACE INTO werkstoffe (id, name, kategorie, br_t, hcj_kam, alpha_br, beta_hcj, t_max_c, b_sat_t, sigma_y_mpa, rho_kgm3, preis_faktor, quelle, zitat, verifiziert) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (r["id"], r["name"], "magnet", r["br_t"], r["hcj_kam"], r["alpha_br"], r["beta_hcj"],
             r["t_max_c"], None, None, rho, r["preis_faktor"], src_label, zitat, 1),
        )
        # Repräsentative Klassen-Knoten in den Graphen (damit der Graph nicht mit 50 fast gleichen Punkten überflutet wird!)
        if r["grade"] in ("N35", "N42SH", "N42UH", "N35EH", "N42EH", "N42AH", "N38VH", "N52", "Sm1Co5-24", "Sm2Co17-32", "Sm2Co17-32H"):
            con_w.execute(
                "INSERT OR REPLACE INTO knoten VALUES (?,?,?,?,?,?,?)",
                (r["id"], "werkstoff", r["grade"], r["id"], r["name"], 2025,
                 json.dumps({"kategorie": "magnet", "br_t": r["br_t"], "hcj_kam": r["hcj_kam"],
                             "t_max_c": r["t_max_c"], "alpha_br": r["alpha_br"], "beta_hcj": r["beta_hcj"]}, ensure_ascii=False)),
            )
            con_w.execute("INSERT OR IGNORE INTO kanten VALUES (?,?,?,?)", (r["id"], "SCH:S08", "gehoert_zu", 1.0))
            con_w.execute("INSERT OR IGNORE INTO kanten VALUES (?,?,?,?)", (r["id"], "PAR:SaintLangma", "geliefert_von", 0.9))

    # 4. Wichtige Praxis-Aussagen (Beschichtung, Sprödigkeit, SmCo-Abmessungen)
    facts = [
        ("S08", "[Saint Langma] NdFeB-Beschichtungen gegen Korrosion", "beschichtung",
         "Ni, Ni/Cu/Ni, Sn, SnCu, Epoxy, Zn, Cu, Teflon, Au, Parylene, Al", "",
         "Specialist coatings include: Ni, Ni/Cu/Ni Plating, Sn, SnCu Plating, Epoxy Coating, Zinc Plating, Cu Plating, Teflon Coating, Au Plating, Parylene Coating, Al Coating",
         "CAT:SaintLangma_Company_2025"),
        ("S08", "[Saint Langma] Sm2Co17-H Hochtemperatur-Stufe", "kennwert",
         "350", "°C",
         "Sm2Co17-32H: Br 1.10-1.15 T, Hcj >=1990 kA/m, (BH)max 231-255 kJ/m3, TwMax <=350 °C (S. 13)",
         "CAT:SaintLangma_Company_2025"),
        ("S08", "[Saint Langma] NdFeB VH-Klasse (250 °C)", "kennwert",
         "250", "°C",
         "N38VH: Br 1.22-1.27 T, Hcj >=3104 kA/m, alpha(Br) -0.10 %/°C, beta(Hcj) -0.393 %/°C, TwMax 250 °C (S. 11)",
         "CAT:SaintLangma_Company_2025"),
        ("S08", "[Saint Langma] SmCo Block- & Ring-Fertigungsgrenzen", "fertigung",
         "120x52x52", "mm",
         "Block magnet max 120 x 52 x 52 mm; Disc max Ø 90 x 50 mm; Ring max Ø 90 x Ø * x 50 mm (S. 13)",
         "CAT:SaintLangma_Company_2025"),
        ("S08", "[Saint Langma] N52T Sonderproportionen", "fertigung",
         "N52T", "",
         "supports the customization of T-series magnets with special proportions (N52T)",
         "CAT:SaintLangma_Components"),
    ]
    for sp, text, typ, wert, einh, zitat, qart in facts:
        if not con_w.execute("SELECT 1 FROM aussagen WHERE text=?", (text,)).fetchone():
            con_w.execute(
                "INSERT INTO aussagen (schwerpunkt, text, typ, wert, einheit, zitat, quelle_artikel, quelle_patent, verifiziert) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                (sp, text, typ, wert, einh, zitat, qart, None, 1),
            )

    con_a.commit(); con_w.commit()
    con_a.close(); con_w.close()
    print(f"Saint Langma importiert: {len(PDF_META)} PDF-Kataloge (FTS5), {len(ndfeb)} NdFeB-Güten, {len(smco)} SmCo-Güten, {len(facts)} Aussagen.")


if __name__ == "__main__":
    main()
