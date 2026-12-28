"""Offline-Tests für das Experten-Gremium (Jury-Konzept: Scores, Synthese, Panel, QS, Modelle).

Kein LLM-Bedarf — nur Parsing, Panel-Auswahl, Modell-Auflösung, QS-Datenbereinigung
und Report-Zusammenbau. Der Live-Pfad (Prompt + Synthese-Call) wird im echten
Berichtslauf mit Ollama geprüft.

    python3 test_experten_gremium.py
"""
from contextlib import contextmanager
import json
import os
import sys

import ema_experts as E
import ema_modelle as M
import ema_report as R

FEHLER = []


def check(name: str, cond: bool, detail: str = ""):
    if cond:
        print(f"  ✓ {name}")
    else:
        FEHLER.append(name)
        print(f"  ✗ {name}  {detail}")


@contextmanager
def temp_env(**kwargs):
    """Temporäre Umgebungsvariablen mit garantiertem Zurücksetzen (inkl. None = löschen)."""
    saved = {k: os.environ.get(k) for k in kwargs}
    try:
        for k, v in kwargs.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        yield
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def main() -> int:
    print("Standardmodell & 100k In/Out")
    with temp_env(CAE_LLM_MODEL=None, CAE_LLM_NUM_CTX=None, CAE_LLM_NUM_PREDICT=None):
        check("DEFAULT_MODEL ist muse-glimmer-1.5:ctx100k (wenn kein Env)",
              R.DEFAULT_MODEL == "muse-glimmer-1.5:ctx100k" or bool(os.environ.get("CAE_LLM_MODEL")),
              R.DEFAULT_MODEL)
        check("DEFAULT_NUM_CTX == 100000", R.DEFAULT_NUM_CTX == 100000, str(R.DEFAULT_NUM_CTX))
        check("DEFAULT_NUM_PREDICT == 100000", R.DEFAULT_NUM_PREDICT == 100000, str(R.DEFAULT_NUM_PREDICT))
        check("BEVORZUGT enthält muse-glimmer-1.5:ctx100k und qwen4:ctx100k",
              M.BEVORZUGT[:2] == ("muse-glimmer-1.5:ctx100k", "qwen4:ctx100k"),
              str(M.BEVORZUGT))

    print("Score-Parsing (_parse_score)")
    check("Komma-Dezimal", E._parse_score("Der Befund ist gut.\nGesamtwertung: 7,5/10") == 7.5)
    check("Ganzzahl", E._parse_score("Gesamtwertung: 8/10") == 8.0)
    check("Bold-Variante", E._parse_score("**Gesamtwertung:** 6,0 / 10") == 6.0)
    check("Bold-Wert-Variante", E._parse_score("Gesamtwertung: **8,5/10**") == 8.5)
    check("Außerhalb 0–10 (12)", E._parse_score("Gesamtwertung: 12/10") is None)
    check("Dreistellig (100/10 -> None, nicht 10)", E._parse_score("Gesamtwertung: 100/10") is None)
    check("Negativ (-5/10 -> None, nicht 5)", E._parse_score("Gesamtwertung: -5/10") is None)
    check("Vorherige Zahl im Fließtext ignoriert, letzte Zeile zählt",
          E._parse_score("Die Gesamtwertung der 3 Varianten ist gut.\nGesamtwertung: 8/10") == 8.0)
    check("Keine Wertung", E._parse_score("keine wertung vorhanden") is None)
    check("Leerer Text", E._parse_score("") is None)

    print("Score-Zeile entfernen (_strip_score_line)")
    check("Zeile am Ende",
          E._strip_score_line("Absatz eins.\n\nGesamtwertung: 7/10") == "Absatz eins.")
    check("Ohne Score unverändert", E._strip_score_line("nur text") == "nur text")
    check("Mehrere Score-Zeilen",
          E._strip_score_line("Befund.\nGesamtwertung: 3/10\nGesamtwertung: 4/10") == "Befund.")
    check("Bullet-Score-Zeile entfernt",
          E._strip_score_line("Befund.\n- **Gesamtwertung:** 7/10\n\n") == "Befund.")
    check("Heading-Score-Zeile entfernt",
          E._strip_score_line("Befund.\n### Gesamtwertung: 7/10") == "Befund.")

    print("Label-Formatierung (_score_label)")
    check("7.5 -> 7,5/10", E._score_label(7.5) == "7,5/10")
    check("None -> k. A.", E._score_label(None) == "k. A.")

    print("Panel-Auswahl (_panel_experts)")
    results, meta = {}, {}
    with temp_env(CAE_EXPERT_KEYS=None):
        basis = [e["key"] for e in E._panel_experts(results, meta)]
        check("Bedingte Experten ohne Daten aus",
              "em3d" not in basis and "kuehlung" not in basis, str(basis))
    with temp_env(CAE_EXPERT_KEYS="temperatur,em_feld,unsinn,temperatur"):
        panel = [e["key"] for e in E._panel_experts(results, meta)]
        check("CAE_EXPERT_KEYS: Auswahl + Reihenfolge, Fremdes & Duplikate weg",
              panel == ["temperatur", "em_feld"], str(panel))
    with temp_env(CAE_EXPERT_KEYS="ganz_unbekannt"):
        check("Nur Fremdes -> Basis-Panel",
              [e["key"] for e in E._panel_experts(results, meta)] == basis)
    with temp_env(CAE_EXPERT_KEYS="em3d"):
        check("Bedingung schlägt Panel-Auswahl (keine 3D-Daten)",
              [e["key"] for e in E._panel_experts(results, meta)] == basis)

    print("Modell pro Rolle (_expert_model / _rolle_modell)")
    with temp_env(CAE_EXPERT_MODEL_TEMPERATUR="qwen4:ctx100k",
                  CAE_EXPERT_MODEL_QS="qwen4:ctx100k",
                  CAE_EXPERT_MODEL=None):
        check("Env-Modell für Experte",
              E._expert_model({"key": "temperatur"}, "basis") == "qwen4:ctx100k")
        check("Dict-Modell vor Env",
              E._expert_model({"key": "temperatur", "model": "dict-modell"}, "basis") == "dict-modell")
        check("Fallback auf Basis",
              E._expert_model({"key": "luftspalt"}, "basis") == "basis")
        check("CAE_EXPERT_MODEL_QS schlägt übergebenes Basis-Modell",
              E._rolle_modell("QS", base_model="basis") == "qwen4:ctx100k")
        check("Explizites qs_model schlägt Env",
              E._rolle_modell("QS", base_model="basis", explizit="muse-glimmer-1.5:ctx100k")
              == "muse-glimmer-1.5:ctx100k")

    print("Bool-Env-Schalter (_env_aktiv)")
    with temp_env(CAE_EXPERT_SYNTHESE="0", CAE_EXPERT_SYNTHES="1"):
        check("CAE_EXPERT_SYNTHESE=0 schaltet aus",
              E._env_aktiv("CAE_EXPERT_SYNTHESE", "CAE_EXPERT_SYNTHES", default=True) is False)
    with temp_env(CAE_EXPERT_SYNTHESE=None, CAE_EXPERT_SYNTHES="0"):
        check("Altname CAE_EXPERT_SYNTHES=0 bleibt kompatibel",
              E._env_aktiv("CAE_EXPERT_SYNTHESE", "CAE_EXPERT_SYNTHES", default=True) is False)

    print("Synthese-Kontext (_synthese_befunde)")
    experts = [e for e in E._EXPERTS if e["key"] in ("em_feld", "luftspalt")]
    ctx = E._synthese_befunde(
        experts,
        {"em_feld": "**Gutes Feld.** Weiterer Befund.",
         "luftspalt": "*Analyse nicht verfügbar: Timeout*"},
        {"em_feld": 8.0, "luftspalt": None})
    check("Bold-Befund bleibt in Synthese drin", "EM-Feld-Analyse" in ctx and "Gutes Feld" in ctx)
    check("Fehlgeschlagener Experte raus", "Luftspalt-Analyse" not in ctx)

    print("Report-Zusammenbau (assemble_expert_section)")
    out = {
        "temperatur": "Thermik grenzwertig.",
        "em_feld": "Das Feld ist gut.",
        "__scores__": {"em_feld": 8.0, "temperatur": 6.0},
        "__durchschnitt__": 7.0,
        "__synthese__": "Zusammenfassend tragfähig. Empfehlung: Kühlung nachrüsten.",
    }
    md = E.assemble_expert_section(out)
    check("Reihenfolge aus expert_outputs (CAE_EXPERT_KEYS) erhalten",
          md.index("Thermische Analyse") < md.index("EM-Feld-Analyse"))
    check("Score am Abschnittsende", "**Gesamtwertung: 8/10**" in md)
    check("Gremiums-Abschnitt", "## Gesamtbewertung des Gremiums" in md)
    check("Python-Durchschnitt", "_Durchschnitt der Expertenwerte: 7/10_" in md)
    check("Synthese-Text", "Kühlung nachrüsten" in md)

    md2 = E.assemble_expert_section({"em_feld": "text", "__scores__": {"em_feld": 9.0}})
    check("Ohne Synthese: Score ja, Gremium nein",
          "Gesamtwertung: 9/10" in md2 and "Gremium" not in md2)
    md3 = E.assemble_expert_section({"em_feld": "text", "__scores__": {"em_feld": None}})
    check("Score None -> keine Score-Zeile", "Gesamtwertung" not in md3)

    md4 = E.assemble_expert_section_compare(
        {"temperatur": "V1 kühler.", "em_feld": "Variante 2 ist besser.",
         "__scores__": {"temperatur": 8.0, "em_feld": 7.0}})
    check("Vergleichs-Bericht mit Score", "**Gesamtwertung: 7/10**" in md4)
    check("Vergleichs-Bericht zählt dynamisch (2 Experten)", "(2 Experten)" in md4)
    check("Vergleichs-Bericht behält Reihenfolge",
          md4.index("Thermische Analyse") < md4.index("EM-Feld-Analyse"))

    print("QS-Prüfer (Verdict & Rohdatenbereinigung)")
    check("QS-Verdict: bestanden", E.parse_qs_verdict("Alles geprüft.\nPrüfverdict: bestanden") == "bestanden")
    check("QS-Verdict: beanstandet",
          E.parse_qs_verdict("Befund A: 67 % statt 42 %.\nPrüfverdict: beanstandet") == "beanstandet")
    check("QS-Verdict: nicht prüfbar", E.parse_qs_verdict("Prüfverdict: nicht prüfbar") == "nicht prüfbar")
    check("QS-Verdict: Bold-Label (**Prüfverdict:** bestanden)",
          E.parse_qs_verdict("Alles ok.\n**Prüfverdict:** bestanden") == "bestanden")
    check("QS-Verdict: Bold-Wert (Prüfverdict: **beanstandet**)",
          E.parse_qs_verdict("Fehler.\nPrüfverdict: **beanstandet**") == "beanstandet")
    check("QS-Verdict: zweizeilig (nicht\\nprüfbar)",
          E.parse_qs_verdict("Daten fehlen.\nPrüfverdict: nicht\nprüfbar") == "nicht prüfbar")
    check("QS-Verdict: fehlt -> None", E.parse_qs_verdict("ohne Verdict") is None)
    check("QS-Verdict: letzte gültige Zeile zählt",
          E.parse_qs_verdict("Prüfverdict: gelobt\nPrüfverdict: beanstandet") == "beanstandet")
    check("QS-Strip: entfernt Bold-Verdict sauber",
          E._strip_verdict_line("Befund.\n**Prüfverdict:** bestanden") == "Befund.")
    check("QS-Strip: entfernt zweizeiliges Verdict sauber",
          E._strip_verdict_line("Befund.\nPrüfverdict: nicht\nprüfbar") == "Befund.")
    check("QS-Strip: ungültiges Verdict wird NICHT still gelöscht",
          "gelobt" in E._strip_verdict_line("Befund.\nPrüfverdict: gelobt"))

    rd = E._qs_rawdata(
        {
            "cad_images": {"iso": "A" * 50000},
            "structural_sweep_chart_b64": "B" * 50000,
            "em": {
                "field_b64": "C" * 50000,
                "inline_img": "data:image/png;base64," + "D" * 1000,
                "gap_samples": list(range(50)),
                "perf": {"eff": 96.2},
            },
            "thermal": {"T_winding_C": 122.5},
        },
        {"geom": {"R_out": 73}},
    )
    rd_json = json.dumps(rd, ensure_ascii=False, separators=(",", ":"))
    check("QS-Rohdaten: lange Liste gekürzt",
          len(rd["results"]["em"]["gap_samples"]) == 13 and "50" in rd["results"]["em"]["gap_samples"][-1])
    check("QS-Rohdaten: Base64/Bilder entfernt, Kennwerte erhalten",
          "field_b64" not in rd_json and "cad_images" not in rd_json
          and "122.5" in rd_json and "96.2" in rd_json and len(rd_json) < 1000,
          f"len={len(rd_json)}")

    qs = {"text": "Befund A — 67 % statt 42 % (Abschnitt 3).\nGeprüft und bestätigt: η = 96,2 % (results.em.performance.eff).",
          "verdict": "beanstandet"}
    mdq = E.assemble_qs_section(qs)
    check("QS-Sektion: Verdict-Kopfzeile", "**Prüfverdict: beanstandet**" in mdq)
    check("QS-Sektion: Titel", "QS-Prüfung des Berichts" in mdq)
    check("QS-Sektion: leer bei leerem Befund", E.assemble_qs_section({"text": "", "verdict": None}) == "")

    print("run_qs_pruefer: Modell-Vorrang & Prompt (mit Mock)")
    orig_call = E._call
    called = {}
    try:
        def fake_call(prompt, model=None, timeout=300):
            called["model"] = model
            called["prompt"] = prompt
            return "Alles geprüft.\n**Prüfverdict:** bestanden"
        E._call = fake_call
        with temp_env(CAE_EXPERT_MODEL_QS="qwen4:ctx100k"):
            res_qs = E.run_qs_pruefer("Bericht mit 96,2 %", {"em": {"eff": 96.2}}, {},
                                      model="muse-glimmer-1.5:ctx100k")
        check("run_qs_pruefer respektiert CAE_EXPERT_MODEL_QS trotz model-Argument",
              called.get("model") == "qwen4:ctx100k" and res_qs["verdict"] == "bestanden",
              str(called.get("model")))
        check("QS-Prompt ohne Batterie-Relikt (Zelle/Modul/Pack)",
              "Zelle/Modul/Pack" not in called.get("prompt", ""))
    finally:
        E._call = orig_call

    print("Checkpointing, Resume, Abbruch & Vergleichs-Synthese (mit Mock)")
    import tempfile
    orig_call = E._call
    try:
        calls = []

        def fake_call_2(prompt, model=None, timeout=300):
            calls.append(model)
            return "Kurzer Befund mit Kennwerten.\nGesamtwertung: 8,0/10"

        E._call = fake_call_2
        with tempfile.TemporaryDirectory() as tmp:
            ckpt = os.path.join(tmp, "expert_outputs.json")
            # 1) Abbruch nach erstem Experten
            calls.clear()
            aborted = False
            try:
                E.run_expert_agents(
                    {}, {}, model="muse-glimmer-1.5:ctx100k",
                    panel_keys=["em_feld", "temperatur"],
                    checkpoint_path=ckpt,
                    abort_cb=lambda: len(calls) >= 1,
                )
            except E.ReportAborted:
                aborted = True
            check("Abbruch wirft ReportAborted nach erstem Schritt",
                  aborted and len(calls) == 1, f"aborted={aborted}, calls={len(calls)}")
            check("Zwischenstand nach Abbruch gespeichert",
                  os.path.isfile(ckpt) and "em_feld" in json.load(open(ckpt)))

            # 2) Fortsetzen (Resume) überspringt em_feld, rechnet nur temperatur + Synthese
            calls.clear()
            res_res = E.run_expert_agents(
                {}, {}, model="muse-glimmer-1.5:ctx100k",
                panel_keys=["em_feld", "temperatur"],
                checkpoint_path=ckpt,
                resume=True,
                synthese=True,
            )
            check("Resume überspringt em_feld (nur 2 Calls: temperatur + Synthese)",
                  len(calls) == 2 and "em_feld" in res_res and "__synthese__" in res_res,
                  f"calls={len(calls)}, keys={list(res_res.keys())}")

            # 3) Vergleichsbericht mit Synthese + Durchschnitt im Markdown
            calls.clear()
            cmp_out = E.run_expert_agents_compare(
                [{"name": "V1", "results": {}, "meta": {}},
                 {"name": "V2", "results": {}, "meta": {}}],
                model="qwen4:ctx100k",
                panel_keys=["em_feld", "temperatur"],
                synthese=True,
            )
            cmp_md = E.assemble_expert_section_compare(cmp_out)
            check("Vergleichs-Gremium erzeugt Durchschnitt & Synthese",
                  cmp_out.get("__durchschnitt__") == 8.0 and bool(cmp_out.get("__synthese__")))
            check("Vergleichs-Markdown zeigt Gesamtbewertung & Durchschnitt",
                  "### Gesamtbewertung des Gremiums" in cmp_md and "8/10" in cmp_md)
    finally:
        E._call = orig_call

    print("Arbeitsmodelle-Filter & Sehmodell")
    import ema_magnetschluss as MS
    check("SEH_MODELL ist muse-glimmer-1.5:ctx100k (wenn kein Env)",
          MS.SEH_MODELL == "muse-glimmer-1.5:ctx100k" or bool(os.environ.get("CAE_SEH_MODELL")),
          MS.SEH_MODELL)
    arb = M.arbeitsmodelle()
    arb_ids = [x["modell"] for x in arb]
    check("arbeitsmodelle() filtert Mini-/Rollenspielmodelle aus",
          all("stiefmutter" not in mid and "-actor:" not in mid and "embed" not in mid for mid in arb_ids),
          str(arb_ids))

    print()
    if FEHLER:
        print(f"{len(FEHLER)} FEHLGESCHLAGEN: {FEHLER}")
        return 1
    print("ALLE EXPERTEN-GREMIUM-TESTS OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
