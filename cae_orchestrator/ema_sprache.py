"""Lokale Sprach-Ein- und Ausgabe (STT + TTS) fuer den E-Maschinen-Agenten.

Nutzt ``pi-speech`` aus ``WismutHansen/pi-roam-voice`` (``badlogic/pi-roam-voice``):
  - 100 % lokal auf der CPU (0 MB GPU-VRAM -> RTX 3090 bleibt fuer Ollama/FluidX3D/Blender frei!)
  - STT: Silero VAD + Parakeet TDT 0.6B v3 (25 europaeische Sprachen, 4,7 % WER Deutsch)
  - TTS: Supertonic 3 (schnell, 38-151 ms) und optional Qwen3-TTS 1.7B (warmes Deutsch)

Dieses Modul beruehrt KEINES der 13 physikalischen Rechenmodule aus ``ema_werkzeugstand.py``.

Routen (ueber ``registriere(app)``):
  GET  /sprache/status        - Zustand von Binary, Modellen, Stimmen & HTTPS-Port
  POST /sprache/laden         - startet Download von parakeet+supertonic (oder qwen)
  POST /sprache/hoeren        - Audio (webm/ogg/mp4/wav) -> ffmpeg 16kHz WAV -> Parakeet Text
  POST /sprache/sprechen      - {text, voice?, engine?, language?, speed?} -> audio/wav
  POST /m/agent/frage         - Smartphone-Kurzzugang zum laufenden PI-Agenten (Token-geschuetzt)
  GET  /m/agent/status        - Zustand & letzte Antwort des PI-Agenten fuers Smartphone
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import shutil
import socket
import ssl
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from flask import Response, jsonify, request

# Offizielles, SHA-256-verankertes Release-Binary aus WismutHansen/pi-roam-voice (v0.4.0)
PI_SPEECH_COMMIT = "bc88bd6305ac85f8832a03f42a58d0303408f847"
PI_SPEECH_URL = (
    f"https://raw.githubusercontent.com/badlogic/pi-roam-voice/"
    f"{PI_SPEECH_COMMIT}/bin/pi-speech-linux-x64"
)
PI_SPEECH_SHA256 = "fc5163a2988e748c1f2409b8748d4c4e334cfbbcbe89bcf8b0206147a4096cec"

DATA_DIR = Path.home() / ".cache" / "pi-speech"
BIN_PATH = DATA_DIR / "bin" / "pi-speech-linux-x64"
HTTPS_PORT_DEFAULT = 5443

_LOCK = threading.Lock()
_PROC: subprocess.Popen | None = None
_PORT: int = 0
_TOKEN: str = ""
_HTTPS_PORT: int = 0
_LETZTER_FEHLER: str = ""


def _sha256(pfad: Path) -> str:
    h = hashlib.sha256()
    with pfad.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def binary_sicherstellen() -> tuple[bool, str]:
    """Prueft das lokale pi-speech-Binary (oder laedt es einmalig mit SHA-256-Pruefung)."""
    if BIN_PATH.is_file() and os.access(BIN_PATH, os.X_OK):
        return True, str(BIN_PATH)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    BIN_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = BIN_PATH.with_suffix(".tmp")
    try:
        urllib.request.urlretrieve(PI_SPEECH_URL, tmp)
        got = _sha256(tmp)
        if got != PI_SPEECH_SHA256:
            tmp.unlink(missing_ok=True)
            return False, f"SHA-256-Pruefung fehlgeschlagen ({got[:12]} != {PI_SPEECH_SHA256[:12]})"
        tmp.chmod(0o755)
        tmp.replace(BIN_PATH)
        return True, str(BIN_PATH)
    except Exception as e:
        tmp.unlink(missing_ok=True)
        return False, f"Download von pi-speech fehlgeschlagen: {e}"


def _daemon_starten() -> tuple[bool, str]:
    """Startet pi-speech lokal auf 127.0.0.1 (PORT=0, --with-parent), falls noch nicht aktiv."""
    global _PROC, _PORT, _TOKEN, _LETZTER_FEHLER
    with _LOCK:
        if _PROC is not None and _PROC.poll() is None and _PORT > 0:
            return True, ""
        ok, info = binary_sicherstellen()
        if not ok:
            _LETZTER_FEHLER = info
            return False, info
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        _TOKEN = secrets.token_hex(24)
        env = os.environ.copy()
        env["VOICE_TOKEN"] = _TOKEN
        env["HOST"] = "127.0.0.1"
        env["PORT"] = "0"
        env["VOICE_IDLE_S"] = "600"
        try:
            proc = subprocess.Popen(
                [str(BIN_PATH), "serve", "--with-parent", "--data", str(DATA_DIR)],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                env=env,
            )
        except Exception as e:
            _LETZTER_FEHLER = f"Start von pi-speech gescheitert: {e}"
            return False, _LETZTER_FEHLER

        # Erste JSON-Zeile {"listening": <port>} abwarten
        port = 0
        t0 = time.time()
        while time.time() - t0 < 10.0:
            if proc.poll() is not None:
                err = (proc.stderr.read() if proc.stderr else "")[:300]
                _LETZTER_FEHLER = f"pi-speech beendet ({proc.returncode}): {err}"
                return False, _LETZTER_FEHLER
            line = proc.stdout.readline() if proc.stdout else ""
            if line:
                try:
                    obj = json.loads(line.strip())
                    if "listening" in obj:
                        port = int(obj["listening"])
                        break
                except ValueError:
                    pass
        if port <= 0:
            proc.terminate()
            _LETZTER_FEHLER = "pi-speech meldete keinen Port innerhalb 10 s"
            return False, _LETZTER_FEHLER
        _PROC = proc
        _PORT = port
        _LETZTER_FEHLER = ""
        return True, ""


def _req(method: str, pfad: str, body: bytes | None = None,
         ctype: str | None = None, timeout: float = 60.0) -> tuple[int, bytes, str]:
    ok, err = _daemon_starten()
    if not ok:
        return 503, json.dumps({"ok": False, "error": err}).encode("utf-8"), "application/json"
    url = f"http://127.0.0.1:{_PORT}{pfad}"
    headers = {"Authorization": f"Bearer {_TOKEN}"}
    if ctype:
        headers["Content-Type"] = ctype
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read(), resp.headers.get("Content-Type", "application/json")
    except urllib.error.HTTPError as e:
        return e.code, e.read(), e.headers.get("Content-Type", "application/json")
    except Exception as e:
        return 502, json.dumps({"ok": False, "error": str(e)}).encode("utf-8"), "application/json"


def text_fuer_sprache(raw: str, max_zeichen: int = 1200) -> str:
    """Bereitet Markdown/Techniktext fuer fluessige deutsche Sprachausgabe auf."""
    if not raw:
        return ""
    s = raw
    # Codebloecke & Tabellenzeilen kompakt ersetzen
    s = re.sub(r"```[\s\S]*?```", " Siehe Ausgabe im Fenster. ", s)
    s = re.sub(r"`([^`]+)`", r"\1", s)
    # Markdown-Links [Text](url) -> Text
    s = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", s)
    s = re.sub(r"https?://\S+", "", s)
    # Tabellen & Trennlinien entfernen
    zeilen = []
    for z in s.splitlines():
        zt = z.strip()
        if not zt:
            continue
        if re.match(r"^\|?[\s:|-]+\|?$", zt):
            continue
        if zt.startswith("|") and zt.endswith("|"):
            zellen = [c.strip() for c in zt.strip("|").split("|") if c.strip()]
            zt = ", ".join(zellen) + "."
        zt = re.sub(r"^[#>*\-•]+\s*", "", zt)
        zeilen.append(zt)
    s = " ".join(zeilen)
    # Formatierungszeichen weg
    s = re.sub(r"[*_~]+", "", s)
    # Technische Abkuerzungen sprechbar machen
    ersetzungen = [
        (r"\b1/min\b", "Umdrehungen pro Minute"),
        (r"\brpm\b", "Umdrehungen pro Minute"),
        (r"\bkWh/100\s*km\b", "Kilowattstunden pro 100 Kilometer"),
        (r"\bkW\b", "Kilowatt"),
        (r"\bNm\b", "Newtonmeter"),
        (r"\bmbar\b", "Millibar"),
        (r"\bMPa\b", "Megapascal"),
        (r"\bmm³\b", "Kubikmillimeter"),
        (r"\bmm\b", "Millimeter"),
        (r"°C", "Grad Celsius"),
        (r"µF", "Mikrofarad"),
        (r"Δ", "Delta "),
        (r"η", "Wirkungsgrad "),
        (r"Ø", "Durchmesser "),
    ]
    for pat, rep in ersetzungen:
        s = re.sub(pat, rep, s)
    s = re.sub(r"\s+", " ", s).strip()
    if len(s) > max_zeichen:
        # Sauber an Satzgrenze abschneiden
        cut = s[:max_zeichen]
        m = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
        s = (cut[: m + 1] if m > max_zeichen * 0.5 else cut) + " Weitere Details stehen im Text."
    return s


def _zu_wav_16k(audio_bytes: bytes, ext_hint: str = ".webm", min_sekunden: float = 5.2) -> tuple[bytes | None, str]:
    """Wandelt beliebiges Browser-Audio via ffmpeg in 16 kHz mono PCM16 WAV um.

    pi-speech /transcribe verlangt 5..30 s WAV: kuerzere Sprachschnipsel werden
    mit apad exakt auf ``min_sekunden`` (Stille am Ende) aufgefuellt, damit auch
    kurze Befehle wie „Stopp“ oder „Wie hoch ist das Moment?“ sofort erkannt werden!
    """
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return None, "ffmpeg nicht gefunden"
    with tempfile.TemporaryDirectory(prefix="ema_stt_") as td:
        inp = Path(td) / f"in{ext_hint if ext_hint.startswith('.') else '.webm'}"
        out = Path(td) / "out.wav"
        inp.write_bytes(audio_bytes)
        cmd = [
            ffmpeg, "-y", "-v", "error", "-i", str(inp),
            "-ac", "1", "-ar", "16000",
            "-af", f"apad=whole_dur={min_sekunden:.2f}",
            "-t", "29.5",
            "-c:a", "pcm_s16le", str(out),
        ]
        res = subprocess.run(cmd, capture_output=True, text=True)
        if res.returncode != 0 or not out.is_file():
            return None, f"ffmpeg-Konvertierung fehlgeschlagen: {res.stderr[:200]}"
        return out.read_bytes(), ""


def _tls_zertifikat_sicherstellen() -> tuple[Path | None, Path | None]:
    """Erzeugt einmalig ein lokales SAN-Zertifikat fuer HTTPS (:5443) fuers Smartphone-Mikrofon."""
    crt = DATA_DIR / "ema_tls.crt"
    key = DATA_DIR / "ema_tls.key"
    if crt.is_file() and key.is_file():
        return crt, key
    openssl = shutil.which("openssl")
    if not openssl:
        return None, None
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    lan_ip = "127.0.0.1"
    try:
        import ema_mobil
        lan_ip = ema_mobil.lan_adresse()
    except Exception:
        pass
    san = f"DNS:localhost,IP:127.0.0.1"
    if lan_ip and lan_ip != "127.0.0.1":
        san += f",IP:{lan_ip}"
    cmd = [
        openssl, "req", "-x509", "-newkey", "rsa:2048", "-nodes",
        "-keyout", str(key), "-out", str(crt), "-days", "825",
        "-subj", "/CN=EMA-Sprachagent-Lokal",
        "-addext", f"subjectAltName={san}",
    ]
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        return None, None
    try:
        key.chmod(0o600)
    except OSError:
        pass
    return crt, key


def starte_https_nebenserver(app, port: int = HTTPS_PORT_DEFAULT) -> int:
    """Startet einen leichtgewichtigen HTTPS-Listener parallel zu :5000 (fuer Handy-Mikrofon!)."""
    global _HTTPS_PORT
    crt, key = _tls_zertifikat_sicherstellen()
    if not crt or not key:
        return 0
    try:
        from werkzeug.serving import make_server
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(str(crt), str(key))
        srv = make_server("0.0.0.0", port, app, threaded=True, ssl_context=ctx)
        t = threading.Thread(target=srv.serve_forever, name="ema-https-voice", daemon=True)
        t.start()
        _HTTPS_PORT = port
        return port
    except Exception as e:
        print(f"  (HTTPS-Nebenserver :{port} nicht gestartet: {e})")
        return 0


def _mobil_token_pruefen() -> bool:
    """Prueft bei /m/*-Aufrufen von aussen das bestehende Mobil-Token."""
    if request.remote_addr in ("127.0.0.1", "::1"):
        return True
    try:
        import ema_mobil
        tok = request.headers.get("X-Mobil-Token") or request.args.get("t") or ""
        return bool(tok) and secrets.compare_digest(tok, ema_mobil.token())
    except Exception:
        return False


def registriere(app):
    """Haengt alle Sprach- und Smartphone-Agent-Routen an die bestehende Flask-App."""

    @app.route("/sprache/status", methods=["GET"])
    def sprache_status():
        bin_da = BIN_PATH.is_file()
        laeuft = _PROC is not None and _PROC.poll() is None and _PORT > 0
        models = {}
        voices = []
        fehler = _LETZTER_FEHLER
        if bin_da:
            code, raw, _ = _req("GET", "/models", timeout=8.0)
            if code == 200:
                try:
                    models = json.loads(raw.decode("utf-8"))
                    laeuft = True
                except ValueError:
                    pass
            else:
                try:
                    fehler = json.loads(raw.decode("utf-8")).get("error", fehler)
                except ValueError:
                    pass
            if models.get("state") == "ready":
                vc, vraw, _ = _req("GET", "/voices", timeout=8.0)
                if vc == 200:
                    try:
                        voices = json.loads(vraw.decode("utf-8"))
                    except ValueError:
                        pass
        lan_ip = "127.0.0.1"
        try:
            import ema_mobil
            lan_ip = ema_mobil.lan_adresse()
        except Exception:
            pass
        return jsonify({
            "ok": True,
            "binary_da": bin_da,
            "laeuft": laeuft,
            "models": models,
            "voices": voices,
            "bereit": models.get("state") == "ready",
            "https_port": _HTTPS_PORT,
            "https_url": f"https://{lan_ip}:{_HTTPS_PORT}/m" if _HTTPS_PORT else "",
            "fehler": fehler,
        })

    @app.route("/sprache/laden", methods=["POST", "OPTIONS"])
    def sprache_laden():
        if request.method == "OPTIONS":
            return ("", 204)
        d = request.get_json(silent=True) or {}
        if d.get("qwen"):
            code, raw, _ = _req("POST", "/models/qwen/download", b"{}", "application/json", timeout=15.0)
        else:
            parts = d.get("parts") or ["parakeet", "supertonic"]
            body = json.dumps({"parts": parts}).encode("utf-8")
            code, raw, _ = _req("POST", "/models/download", body, "application/json", timeout=15.0)
        try:
            res = json.loads(raw.decode("utf-8"))
        except ValueError:
            res = {"raw": raw.decode("utf-8", errors="replace")}
        return jsonify({"ok": code in (200, 202), "status": code, "daten": res}), (200 if code in (200, 202) else code)

    @app.route("/sprache/hoeren", methods=["POST", "OPTIONS"])
    def sprache_hoeren():
        if request.method == "OPTIONS":
            return ("", 204)
        if not _mobil_token_pruefen():
            return jsonify({"ok": False, "error": "Ungueltiges Mobil-Token"}), 403

        ext = ".webm"
        if "audio" in request.files:
            f = request.files["audio"]
            raw_audio = f.read()
            if f.filename and "." in f.filename:
                ext = "." + f.filename.rsplit(".", 1)[-1].lower()
        else:
            raw_audio = request.get_data()
            ct = (request.content_type or "").lower()
            if "wav" in ct:
                ext = ".wav"
            elif "ogg" in ct:
                ext = ".ogg"
            elif "mp4" in ct or "m4a" in ct:
                ext = ".mp4"
        if not raw_audio or len(raw_audio) < 512:
            return jsonify({"ok": False, "error": "Keine Audiodaten empfangen"}), 400

        t0 = time.time()
        wav_bytes, err = _zu_wav_16k(raw_audio, ext_hint=ext)
        if not wav_bytes:
            return jsonify({"ok": False, "error": err}), 400

        code, resp_raw, _ = _req("POST", "/transcribe", wav_bytes, "audio/wav", timeout=45.0)
        ms = int((time.time() - t0) * 1000)
        try:
            data = json.loads(resp_raw.decode("utf-8"))
        except ValueError:
            return jsonify({"ok": False, "error": resp_raw.decode("utf-8", errors="replace")[:300]}), 502
        if code != 200:
            return jsonify({"ok": False, "error": data.get("error") or f"pi-speech HTTP {code}"}), code
        return jsonify({"ok": True, "text": (data.get("text") or "").strip(), "ms": ms})

    @app.route("/sprache/sprechen", methods=["POST", "OPTIONS"])
    def sprache_sprechen():
        if request.method == "OPTIONS":
            return ("", 204)
        if not _mobil_token_pruefen():
            return jsonify({"ok": False, "error": "Ungueltiges Mobil-Token"}), 403

        d = request.get_json(silent=True) or {}
        roh = str(d.get("text") or "").strip()
        bereinigt = text_fuer_sprache(roh) if d.get("bereinigen", True) else roh[:1950]
        if not bereinigt:
            return jsonify({"ok": False, "error": "Leerer Text"}), 400

        payload: dict = {
            "text": bereinigt,
            "language": str(d.get("language") or "de"),
            "speed": float(d.get("speed") or 1.05),
        }
        if d.get("voice"):
            payload["voice"] = str(d["voice"])
        if d.get("engine"):
            payload["engine"] = str(d["engine"])

        code, wav_raw, ctype = _req(
            "POST", "/speak",
            json.dumps(payload).encode("utf-8"),
            "application/json",
            timeout=60.0,
        )
        if code != 200:
            return Response(wav_raw, status=code, mimetype=ctype or "application/json")
        return Response(wav_raw, status=200, mimetype="audio/wav",
                        headers={"Cache-Control": "no-store"})

    @app.route("/m/agent/status", methods=["GET"])
    def mobil_agent_status():
        if not _mobil_token_pruefen():
            return jsonify({"ok": False, "error": "Ungueltiges Mobil-Token"}), 403
        import ema_agent
        k = ema_agent.KOEPFE["pi"]
        ab = int(request.args.get("ab", 0))
        evs = []
        n_gesamt = 0
        try:
            with k.sperre:
                roh_evs = list(k.ring)
            n_gesamt = len(roh_evs)
            for idx, ev in enumerate(roh_evs):
                if idx < ab:
                    continue
                if ev.get("art") in ("frage", "text", "bereit", "fehler", "hinweis", "werkzeug"):
                    evs.append({"i": idx, **ev})
        except Exception:
            pass
        return jsonify({
            "ok": True,
            "laeuft": bool(k.laeuft),
            "beschaeftigt": bool(k.beschaeftigt),
            "modell": k.modell or "",
            "projekt": k.projekt or "",
            "n_gesamt": n_gesamt,
            "ereignisse": evs[-80:],
        })

    @app.route("/m/agent/frage", methods=["POST", "OPTIONS"])
    def mobil_agent_frage():
        if request.method == "OPTIONS":
            return ("", 204)
        if not _mobil_token_pruefen():
            return jsonify({"ok": False, "error": "Ungueltiges Mobil-Token"}), 403
        import ema_agent
        from ema_report import DEFAULT_MODEL

        d = request.get_json(silent=True) or {}
        text = str(d.get("text") or "").strip()
        if not text:
            return jsonify({"ok": False, "grund": "Leere Anfrage"}), 400

        k = ema_agent.KOEPFE["pi"]
        if not k.laeuft:
            modell = str(d.get("modell") or DEFAULT_MODEL)
            projekt = str(d.get("projekt") or "")
            res = k.starten(
                modell=modell,
                projekt=projekt,
                system_zusatz=(
                    "Der Nutzer spricht per Smartphone-Sprachmodus mit dir. "
                    "Antworte praegnant und gut vorlesbar auf Deutsch (ohne lange Tabellen)."
                ),
            )
            if not res.get("ok"):
                return jsonify(res), 400
            q = k.fragen(text)
            return jsonify({**res, "frage_ok": bool(q.get("ok"))}), (200 if q.get("ok") else 400)

        if k.beschaeftigt:
            res = k.merken(text)
            return jsonify({**res, "als_hinweis": True})

        res = k.fragen(text)
        return jsonify(res), (200 if res.get("ok") else 400)
