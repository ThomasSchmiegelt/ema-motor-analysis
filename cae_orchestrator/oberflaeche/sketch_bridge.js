// Integration von sketch-to-prompt (3D-STL-Sketcher) und platine-designer
// (H/V-Schaltplan, KiCad 9/10, Rohranordnung) in die Hauptoberflaeche.

let _sketchStatus = null;
let _sketchLoaded = { sketch: false, platine: false };

function _skMsg(kind, text, isErr = false) {
  const el = document.getElementById(kind === 'platine' ? 'platine_msg' : 'sketch_msg');
  if (!el) return;
  el.textContent = text;
  el.style.color = isErr ? '#e57' : '#9cd';
}

async function sketchBridgeRefresh(kind) {
  try {
    const st = await fetch('/sketch_bridge/status').then(r => r.json());
    _sketchStatus = st;
    const badgeId = kind === 'platine' ? 'platine_status' : 'sketch_status';
    const badge = document.getElementById(badgeId);
    if (badge) {
      if (!st.available) {
        badge.textContent = '⚠ nicht gefunden (' + (st.sketch_dir || '') + ')';
        badge.style.color = '#e57';
      } else if (st.running) {
        const nMod = (st.models || []).length;
        badge.textContent = `● aktiv auf :${st.port}` + (nMod ? ` (${nMod} 3D-Modelle)` : '');
        badge.style.color = '#5c6';
      } else {
        badge.textContent = `○ gestoppt (:${st.port})`;
        badge.style.color = '#e6a23c';
      }
    }
    const linkOpen = document.getElementById(kind === 'platine' ? 'platine_open_ext' : 'sketch_open_ext');
    if (linkOpen && st.url_sketch) {
      linkOpen.href = kind === 'platine' ? st.url_designer : st.url_sketch;
    }
    if (st.running) {
      const frameId = kind === 'platine' ? 'platine-rahmen' : 'sketch-rahmen';
      const url = kind === 'platine' ? st.url_designer : st.url_sketch;
      const fr = document.getElementById(frameId);
      if (fr && !_sketchLoaded[kind]) {
        fr.src = url;
        _sketchLoaded[kind] = true;
      }
    }
    return st;
  } catch (e) {
    _skMsg(kind, 'Status nicht erreichbar: ' + e.message, true);
    return null;
  }
}

async function sketchBridgeStart(kind) {
  _skMsg(kind, '⏳ Starte sketch-to-prompt / platine-designer…');
  try {
    const r = await fetch('/sketch_bridge/start', { method: 'POST' });
    const d = await r.json();
    if (!r.ok || !d.ok) {
      _skMsg(kind, '❌ ' + (d.error || 'Start fehlgeschlagen'), true);
      return;
    }
    _sketchLoaded[kind] = false;
    await sketchBridgeRefresh(kind);
    const frameId = kind === 'platine' ? 'platine-rahmen' : 'sketch-rahmen';
    const fr = document.getElementById(frameId);
    if (fr) {
      fr.src = kind === 'platine' ? d.url_designer : d.url_sketch;
      _sketchLoaded[kind] = true;
    }
    _skMsg(kind, `✓ Dienst bereit auf :${d.port}`);
  } catch (e) {
    _skMsg(kind, '❌ ' + e.message, true);
  }
}

async function sketchBridgeActivate(kind) {
  const st = await sketchBridgeRefresh(kind);
  if (st && st.available && !st.running) {
    await sketchBridgeStart(kind);
  }
  if (kind === 'platine') {
    await sketchBridgeLoadMotorContext();
  }
}

function sketchBridgeReload(kind) {
  const frameId = kind === 'platine' ? 'platine-rahmen' : 'sketch-rahmen';
  const fr = document.getElementById(frameId);
  if (!fr || !_sketchStatus) return;
  const base = kind === 'platine' ? _sketchStatus.url_designer : _sketchStatus.url_sketch;
  fr.src = base + (base.includes('?') ? '&' : '?') + '_t=' + Date.now();
  _sketchLoaded[kind] = true;
}

async function sketchBridgeExportMotor() {
  const pid = (window._activeProject && window._activeProject.id) || '';
  if (!pid) {
    _skMsg('sketch', '⚠ Kein aktives Projekt — erst auf Tab ① Projekt wählen.', true);
    return;
  }
  _skMsg('sketch', `⏳ Exportiere 3D-Bauteile (Stator/Rotor/Magnete/Wicklung) von ${pid}…`);
  try {
    const r = await fetch('/sketch_bridge/export_motor', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ project_id: pid, autostart: true }),
    });
    const d = await r.json();
    if (!r.ok || !d.ok) {
      _skMsg('sketch', '❌ ' + (d.error || 'Export fehlgeschlagen'), true);
      return;
    }
    const teile = Object.keys(d.parts || {}).join(', ');
    _skMsg('sketch', `✓ ${pid} exportiert (${teile}) — im 3D-Sketcher links als Modell wählen.`);
    await sketchBridgeRefresh('sketch');
    sketchBridgeReload('sketch');
  } catch (e) {
    _skMsg('sketch', '❌ ' + e.message, true);
  }
}

async function sketchBridgeLoadMotorContext() {
  const box = document.getElementById('platine_motor_ctx');
  if (!box) return;
  const pid = (window._activeProject && window._activeProject.id) || '';
  if (!pid) {
    box.textContent = 'Kein aktives Motor-Projekt gewählt.';
    box.dataset.prompt = '';
    return;
  }
  try {
    const d = await fetch('/sketch_bridge/motor_context/' + encodeURIComponent(pid)).then(r => r.json());
    if (d.error) { box.textContent = d.error; return; }
    box.textContent = `Motor ${d.label}: ${d.poles || '?'}p/${d.slots || '?'}N · Ø${d.statorOD_mm ?? '?'} mm · ${d.v_dc_V} V / ${d.i_max_A} A`;
    box.dataset.prompt = d.prompt_text || '';
  } catch (e) {
    box.textContent = '';
  }
}

async function sketchBridgeCopyMotorContext() {
  const box = document.getElementById('platine_motor_ctx');
  const txt = (box && box.dataset.prompt) || '';
  if (!txt) {
    _skMsg('platine', '⚠ Kein aktiver Motor-Kontext vorhanden.', true);
    return;
  }
  try {
    await navigator.clipboard.writeText(txt);
    _skMsg('platine', '✓ Motor-Eckdaten in Zwischenablage kopiert (im Platinendesigner in Karte/Agent einfügen).');
  } catch (e) {
    window.prompt('Motor-Eckdaten (Strg+C zum Kopieren):', txt);
  }
}

async function sketchBridgeBuildInverter() {
  const pid = (window._activeProject && window._activeProject.id) || '';
  if (!pid) {
    _skMsg('platine', '⚠ Kein aktives Motor-Projekt — erst auf Tab ① Projekt wählen.', true);
    return;
  }
  const modeSel = document.getElementById('platine_layout_mode');
  const layoutMode = (modeSel && modeSel.value) || 'tube_radial';
  _skMsg('platine', `⏳ Baue 3-Phasen-B6-Leistungselektronik für ${pid}…`);
  try {
    const r = await fetch('/sketch_bridge/build_inverter', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ project_id: pid, layout_mode: layoutMode, beautify: true }),
    });
    const d = await r.json();
    if (!r.ok || !d.ok) {
      _skMsg('platine', '❌ ' + (d.error || 'Erzeugung fehlgeschlagen'), true);
      return;
    }
    const fr = document.getElementById('platine-rahmen');
    if (fr && d.url) {
      fr.src = d.url + '&_t=' + Date.now();
      _sketchLoaded.platine = true;
    }
    const linkOpen = document.getElementById('platine_open_ext');
    if (linkOpen && d.url) linkOpen.href = d.url;
    await sketchBridgeRefresh('platine');
    const cls = (d.inverter_class && d.inverter_class.klasse) || '';
    _skMsg('platine',
      `✓ ${d.project_name} (${cls}, ${d.n_components} Bauteile, ${d.n_wires} Leitungen, f_sw=${d.f_sw_kHz} kHz) geladen!`);
  } catch (e) {
    _skMsg('platine', '❌ ' + e.message, true);
  }
}

async function sketchBridgeAdopt(kind) {
  const pid = (window._activeProject && window._activeProject.id) || '';
  if (!pid) {
    _skMsg(kind, '⚠ Kein aktives Projekt — erst auf Tab ① Projekt wählen.', true);
    return;
  }
  _skMsg(kind, '⏳ Übernehme letzte Skizze/Platine ins Projekt…');
  try {
    const r = await fetch('/sketch_bridge/adopt', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ project_id: pid }),
    });
    const d = await r.json();
    if (!r.ok || !d.ok) {
      _skMsg(kind, '⚠ ' + (d.error || 'Keine Skizze gefunden'), true);
      return;
    }
    _skMsg(kind, `✓ Übernommen nach ${d.rel} (${(d.files || []).length} Dateien, in AUFTRAG.md vermerkt)`);
  } catch (e) {
    _skMsg(kind, '❌ ' + e.message, true);
  }
}

// ── Projekt-Wissensgraph (Tab 🕸 Wissen) ─────────────────────────────────────
function _wissenMsg(text, isErr = false) {
  const el = document.getElementById('wissen_msg');
  if (!el) return;
  el.textContent = text;
  el.style.color = isErr ? '#e57' : '#9cd';
}

function wissenActivate(force = false) {
  const pid = (window._activeProject && window._activeProject.id) || '';
  const badge = document.getElementById('wissen_pid_badge');
  const ext = document.getElementById('wissen_open_ext');
  const fr = document.getElementById('wissen-rahmen');
  if (!pid) {
    if (badge) badge.textContent = '⚠ kein aktives Projekt (Tab ① wählen)';
    if (fr) { fr.src = 'about:blank'; fr.dataset.pid = ''; }
    if (ext) ext.href = '#';
    return;
  }
  const url = '/project/' + encodeURIComponent(pid) + '/wissensgraph';
  if (badge) badge.textContent = `Projekt: ${pid}`;
  if (ext) ext.href = url;
  if (fr && (force || fr.dataset.pid !== pid || !fr.src || fr.src === 'about:blank')) {
    fr.dataset.pid = pid;
    fr.src = url + (force ? '?_t=' + Date.now() : '');
  }
}

function wissenReload() {
  wissenActivate(true);
  _wissenMsg('✓ Wissensgraph aktualisiert');
}

async function wissenExport() {
  const pid = (window._activeProject && window._activeProject.id) || '';
  if (!pid) {
    _wissenMsg('⚠ Kein aktives Projekt gewählt.', true);
    return;
  }
  _wissenMsg('⏳ Exportiere Offline-HTML…');
  try {
    const r = await fetch('/project/' + encodeURIComponent(pid) + '/wissensgraph/export', { method: 'POST' });
    const d = await r.json();
    if (!r.ok || !d.ok) {
      _wissenMsg('❌ ' + (d.error || 'Export fehlgeschlagen'), true);
      return;
    }
    _wissenMsg(`✓ Gespeichert: ${d.path} (${(d.bytes / 1024).toFixed(1)} kB)`);
  } catch (e) {
    _wissenMsg('❌ ' + e.message, true);
  }
}

// ── Vorgangsknotenplan & Autonome Fach-Subagenten (Tab 📋 Ablaufplan) ────────
function _vknMsg(text, isErr = false) {
  const el = document.getElementById('vkn_msg');
  if (!el) return;
  el.textContent = text;
  el.style.color = isErr ? '#e57' : '#9cd';
}

function vknActivate(force = false) {
  const pid = (window._activeProject && window._activeProject.id) || '';
  const badge = document.getElementById('vkn_pid_badge');
  const ext = document.getElementById('vkn_open_ext');
  const fr = document.getElementById('vkn-rahmen');
  if (!pid) {
    if (badge) badge.textContent = '⚠ kein aktives Projekt (Tab ① wählen)';
    if (fr) { fr.src = 'about:blank'; fr.dataset.pid = ''; }
    if (ext) ext.href = '#';
    return;
  }
  const url = '/project/' + encodeURIComponent(pid) + '/vkn';
  if (badge) badge.textContent = `Projekt: ${pid}`;
  if (ext) ext.href = url;
  if (fr && (force || fr.dataset.pid !== pid || !fr.src || fr.src === 'about:blank')) {
    fr.dataset.pid = pid;
    fr.src = url + (force ? '?_t=' + Date.now() : '');
  }
}

function vknReload() {
  vknActivate(true);
  _vknMsg('✓ Ablaufplan synchronisiert');
}

async function vknExport() {
  const pid = (window._activeProject && window._activeProject.id) || '';
  if (!pid) {
    _vknMsg('⚠ Kein aktives Projekt gewählt.', true);
    return;
  }
  _vknMsg('⏳ Exportiere Offline-VKN…');
  try {
    const r = await fetch('/project/' + encodeURIComponent(pid) + '/vkn/export', { method: 'POST' });
    const d = await r.json();
    if (!r.ok || !d.ok) {
      _vknMsg('❌ ' + (d.error || 'Export fehlgeschlagen'), true);
      return;
    }
    _vknMsg(`✓ Gespeichert: ${d.path} (${(d.bytes / 1024).toFixed(1)} kB)`);
  } catch (e) {
    _vknMsg('❌ ' + e.message, true);
  }
}
