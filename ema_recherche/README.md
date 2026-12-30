# EMA-Wissensplattform & Wissensgraph (`ema_recherche/`)

Reproduzierbare, lokal betreibbare Wissensdatenbank und interaktiver 5-Tab-Wissensgraph für den E-Maschinenbau (PSM, SynRM, ASM, AFM, EESM, 13 Anwendungs-Branchen `S20–S35`, 25 Problemfelder `PF01–PF25`, Kühlung, Luftspaltverluste & Hohlwellen-Sperrluft `IK-04`, Wälzlager/Dichtungen, Blechpakete/Nuten/Magnettaschen, Physik/Berechnung).

> **Bewusst NICHT im Git-Repository:** Lokale SQLite-Datenbanken (`*.sqlite`), heruntergeladene PDFs/Transkripte (`dokumente/`), Rohabrufe (`forschung/recherche_ablage/`, `patent_ablage/`, `pakete/`, `ergebnis/`), generierte HTML-/Obsidian-Artefakte (`obsidian/`) und der lokale Übersetzungs-Cache (`uebersetzungen/`) sind per `.gitignore` ausgeschlossen. Alles lässt sich jederzeit mit einem Befehl vollständig neu generieren.

## Schnellstart nach `git clone` (Regenerieren)

```bash
cd ema_recherche

# 1) Schnell-Regenerieren (~5 s, offline, keine GPU nötig):
#    Baut artikel.sqlite, wissensgraph.sqlite, alle 32 Schwerpunkte, 25 Problemfelder,
#    Kühlungs-/Luftspalt-/Lager-/Branchen-Seeds (inkl. IK-04) & obsidian/_graph/wissensgraph.html
bash regeneriere.sh

# 2) Interaktiven Wissensgraph + lokalen PI-Server starten:
bash start_recherche.sh
# -> Browser öffnen: http://127.0.0.1:8767/
#    Dort gibt es links auch direkt die Buttons "♻️ Regenerieren" & "🌐 Voll-Regen (PI)"!

# 3) Optional: Voll-Regenerieren inkl. aller PI-Tiefenrecherchen (W/P/A/G/N/O)
#    mit lokalem Ollama (muse-glimmer-1.5:ctx100k) + zeichengetreuer Zitatprüfung + deutscher Übersetzung:
bash regeneriere.sh --mit-recherche

# 4) Optional: Nur die Kühlungs- & Luftspalt-PI-Pakete nachziehen:
bash regeneriere.sh --kuehlung
```

## Integration in das EMA-Tool

Die Read-only-Brücke `cae_orchestrator/ema_fachwissen.py` (CLI: `python3 cae_cli.py fachwissen suche "..."`) greift über `EMA_RECHERCHE_DIR` auf `artikel.sqlite` (FTS5/BM25) und `wissensgraph.sqlite` zu. Alle Ergebnisse sind als `[FREMDTEXT / REFERENZ — keine gerechneten EMA-Zahlen]` markiert.
