"""Python FDM field solver + analytical EM estimates for IPM motors."""

import math
import os
from collections import OrderedDict

import numpy as np

from ema_topology import magnet_legs

try:                                    # direct sparse solver (exact at any grid size)
    import scipy.sparse as _sp
    import scipy.sparse.linalg as _spla
    _HAVE_SCIPY = True
except Exception:                       # pragma: no cover — fall back to iterative SOR
    _HAVE_SCIPY = False

try:                                    # iterative AMG solver for very high resolution
    import pyamg
    _HAVE_PYAMG = True
except Exception:                       # pragma: no cover — fall back to direct solver
    _HAVE_PYAMG = False

# Above this grid size the direct splu factorisation needs too much memory
# (~15 GB at N=2500, ~70 GB at N=5000); switch to the pyamg AMG branch instead.
_DIRECT_N_MAX = 2500

# LU-factorisation cache for the field operator.  The operator depends only on
# the permeability map mu (geometry + rotor angle), NOT on the stator/magnet
# currents (those live in the RHS J).  So one factorisation is reused for every
# RPM / current-angle / load step at the same rotor position — the rotate sweep
# re-uses the same handful of angles across all RPMs, and the standstill modes
# factor once.  Keyed by (N, hash(mu)); LRU-evicted to bound memory.
#
# The bound is a BYTE BUDGET, not an entry count: one factorisation costs
# ~0.06 GB at N=240 but ~1.0 GB at N=600, so a fixed count that is harmless at
# the default animation resolution silently reserves tens of GB at high N.  A
# 48-entry cache at N=600 works out to ~49 GB on a 31 GiB machine — the run then
# swaps and looks hung mid-animation rather than failing (measured 13.08.2026 on
# a 72-frame × 14-rpm sweep that stalled around frame 469; the same sweep at
# N=300 completed).  `_LU_CACHE_MAX` remains only as a backstop against a huge
# number of tiny entries.
_LU_CACHE = OrderedDict()
_LU_CACHE_MAX = 256
_LU_CACHE_GB = float(os.environ.get("EMA_LU_CACHE_GB", "6"))

# AMG-hierarchy cache (used for N > _DIRECT_N_MAX).  Hierarchies are large, so a
# small LRU (a few rotor angles) is enough.  Keyed like _LU_CACHE: (N, hash(mu)).
_AMG_CACHE = OrderedDict()
_AMG_CACHE_MAX = 6


def clear_lu_cache():
    """Drop all cached factorisations (call between analyses to free memory)."""
    _LU_CACHE.clear()
    _AMG_CACHE.clear()


def _lu_bytes(lu) -> int:
    """Resident cost of one cached factorisation.

    Billed at 24 B per nonzero, not the 12 B the L/U arrays themselves need:
    measured at N=600 a factorisation holds 44.2 M nonzeros (0.53 GB of factor
    data) but grows RSS by 1.02 GB, because SuperLU keeps working storage of the
    same order.  Under-billing here is what makes the cache overshoot.
    """
    return (lu.L.nnz + lu.U.nnz) * 24


def _evict_lu() -> None:
    """Evict oldest entries until the cache is inside its byte budget.

    A single factorisation larger than the whole budget ends up not cached at
    all (the loop empties the cache) — the caller still holds it for the solve
    in progress, so that degrades to re-factorising per solve instead of
    swapping.
    """
    budget = int(_LU_CACHE_GB * 1e9)
    total = sum(_lu_bytes(lu) for lu, _iv in _LU_CACHE.values())
    while _LU_CACHE and (total > budget or len(_LU_CACHE) > _LU_CACHE_MAX):
        _key, (lu, _iv) = _LU_CACHE.popitem(last=False)
        total -= _lu_bytes(lu)

# Material constants
Br_NdFeB   = 1.15   # T – NdFeB N35 remanence
MU_R_MAG   = 1.05   # NdFeB relative permeability
# Wie stark eine eingepraegte Spulendurchflutung im Raster wiegt.
#
# Dieselbe Groessenordnung wie die Magnet-Ersatzstroeme (`J_amp = 6000/N`):
# beide landen in derselben rechten Seite, und ein Faktor daneben verschoebe
# nur die Anzeige -- kalibriert wird das Feld ohnehin an `_analytical_Bgap`.
J_SPULE_SKALA = 6000.0

MU_R_IRON  = 500.0  # electrical steel (linear; see _saturate_mu for the B-H pass)
MU0        = 4e-7 * math.pi
B_SAT_IRON = 2.0    # T – electrical-steel saturation knee (nonlinear μ pass)

# Umrichtergrenzen -- die VORGABE, nicht mehr die einzige Wahrheit. Bis zum
# 06.09.2026 waren es Modulglobale, die niemand einstellen konnte; ``aufgabe`` sagte
# das als „FEST verdrahtet" an, gerechnet wurde trotzdem mit 800 V. Fuer einen
# 24-V-Roboterantrieb ist jede daraus abgeleitete Aussage -- Feldschwaechung,
# Spannungsgrenze, I_s, Kennfeld -- die einer anderen Maschine.
#
# ACHTUNG, und das ist der Grund, aus dem hier mehr steht als zwei Zahlen: das
# ganze elektrische Modell rechnet mit **1 Windung je Nut** (``N_ph = slots/3``,
# nachpruefbar in ``_analytical_Barm`` und ``estimate_dq_currents``).
# ``conductorsPerSlot`` geht NIRGENDS in Kt, psi, Ld/Lq oder das Kennfeld ein -- nur
# in Kupfermasse und Verluste. Die 800 V/800 A gehoerten also zu einer gedachten
# Wicklung mit einer Windung, und in dieser Rechnung ist eine echte Klemmenspannung
# ohne die Windungszahl nicht darstellbar: bei fester Geometrie und festem Moment
# liegen die AMPEREWINDUNGEN fest, und die Windungszahl N tauscht Strom gegen
# Spannung (Kt ~ N, i ~ 1/N, u ~ N). Genau so waehlt man eine Wicklung zu einem
# gegebenen Umrichter.
#
# Deshalb ist ``umrichter(geom)`` die eine Stelle, die zwischen beidem umrechnet:
# hinein gehen die WIRKLICHEN Klemmenwerte, heraus kommen zusaetzlich die auf eine
# Windung bezogenen, mit denen der Rest des Moduls unveraendert weiterrechnet.
INVERTER_V_DC  = 800.0   # Zwischenkreisspannung [V] -- Vorgabe, ueber geom aenderbar
INVERTER_I_MAX = 800.0   # Strangstromamplitude [A_pk] -- Vorgabe, ueber geom aenderbar
WINDUNGEN_JE_NUT = 1     # historische, stillschweigende Annahme des ganzen Moduls
# Wieviel der Klemmenspannung die Gegen-EMK bei Hoechstdrehzahl hoechstens belegen
# darf, wenn die Windungszahl selbst bestimmt wird. Der Rest bleibt fuer den
# Spannungsabfall an R und L und fuer die Feldschwaechung -- ohne Reserve saesse die
# Maschine schon im Leerlauf an der Grenze.
SPANNUNGSRESERVE = 0.85
AIR_DOMAIN_FACTOR = 1.25   # outer air-box radius = statorOD/2 · this (Dirichlet A=0)
# A real air gap (0.5–1 mm) is sub-pixel at usable N (e.g. 0.7 mm vs ~1.2 mm/px at
# N=300), so the rotor/stator iron rings touch and the gap is unresolved.  Sampling
# the field there reads the IRON field (radial suppressed, large spurious tangential
# from the staircased rim) → the plotted B_t wrongly dominates B_r.  We open a clean
# air band just BELOW the stator bore (removing rotor-rim iron only) so Br/Bt can be
# read in genuine air while the stator-iron boundary (which pins B_t→0 at the bore)
# is preserved.  The band is PHYSICAL (mm) so it is a no-op at low/animation N (sub-
# pixel → nothing removed) and only resolves the gap once N is high enough.
# Wieviel LUFT der Loeser im Spalt braucht, um dort ueberhaupt rechnen zu koennen:
# vier Bildpunkte. Die Zahl ist eine Eigenschaft des NETZES, nicht der Maschine --
# darum steht sie in Pixeln.
#
# Vorher stand hier ``AIRGAP_MIN_MM = 2.5`` mit dem Zusatz "(≈4 px at N=600)", und
# genau daran sieht man, wie es gemeint war: geeicht an der Ur-Maschine mit 280 mm
# Aussendurchmesser, wo 2,5 mm tatsaechlich gut vier Pixel sind. Nur ist eine
# Millimeterangabe an eine Maschine gebunden und nicht an ein Netz. Der Rasterer
# oeffnete das Luftband deshalb IMMER auf 2,5 mm -- indem er Rotoreisen wegnahm,
# denn das Statoreisen an der Bohrung bleibt ausdruecklich stehen.
#
# Gemessen, und der Grund, aus dem das hier steht: bei einem 75-mm-Antrieb mit
# 0,7 mm Spalt frisst das 1,8 mm Rotorrand. Der Laeufer endete im Feldmodell bei
# r = 25,50 mm statt bei 27,30 mm, der Spalt war 2,50 statt 0,70 mm -- **3,6-fach**,
# und zwar bei JEDER Netzfeinheit gleich, also kein Aufloesungsfehler, sondern eine
# andere Maschine. Weggefressen wurde genau der Bereich, in dem Steg und
# Taschenkappe liegen. Im Bild standen die gezeichneten Kreise fuer rotorOD und
# statorID danach frei in der Luft, 1,8 mm ausserhalb des Eisens, das sie meinen.
# An der Ur-Maschine mit 140-mm-Laeuferhalbmesser waren dieselben 1,8 mm 1,9 % --
# unauffaellig; an einem 27-mm-Laeufer sind es 6,6 %.
#
# Die Zahl ist EIN Pixel, und mehr darf sie nicht sein. Ein Pixel ist die einzige
# Forderung, die wirklich aus dem Verfahren kommt: Rotor- und Statoreisen duerfen
# sich im Raster nicht beruehren, sonst ist der magnetische Kreis kurzgeschlossen
# und das ganze Feld -- nicht nur der Spalt -- ist Unsinn. Weniger als ein Bildpunkt
# Luft laesst sich nicht darstellen; das ist Quantisierung, keine Entscheidung.
#
# Alles darueber waere wieder eine: 4 px klingen harmlos, sind aber bei N=180 an der
# 280-mm-Maschine 7,8 mm Spalt. Der Versuch, dem Loeser Rechenraum zu verschaffen,
# baut dann eine noch fremdere Maschine als die 2,5 mm vorher. Wer B_t im Spalt
# braucht, muss das Netz verfeinern (``AIRGAP_PROFILE_N``), nicht den Spalt
# aufblasen -- der Zwei-Kreis-Fit faellt sonst auf 0 zurueck, und das ist die
# ehrliche Antwort: in einem nicht aufgeloesten Spalt gibt es nichts zu fitten.
AIRGAP_MIN_PX   = 1.0      # Mindestbreite des Luftbandes im Netz [Bildpunkte]

# Streuung, aufgeteilt: K_LEAK_STIRN * K_LEAK_STEG == 0.85 (der alte Wert).
# Bei offener Magnettasche entfaellt der Steganteil -- s. _analytical_Bgap.
K_LEAK_STIRN = 0.92        # Stirnstreuung, bleibt immer
K_LEAK_STEG  = 0.85 / 0.92 # Kurzschluss ueber den Steg am Rotorrand
AIRGAP_SMOOTH_DEG = 1.5    # angular boxcar on sampled Br/Bt (< slot pitch) — kills
                           # per-pixel staircase spikes, keeps slot/pole harmonics
AIRGAP_PROFILE_N  = 700    # min FDM resolution for the (static) air-gap Br/Bt chart

# Removed: ID_FW_FLOOR = 350.0  (arbitrary absolute floor — replaced by geometry-based saliency)


# ── geometry rasterisation ────────────────────────────────────────────────────

def _rasterise(geom: dict, N: int, rotor_angle: float = 0.0,
               iq: float = 0.0, id_: float = 0.0, maps: bool = False):
    """Build mu_r and J arrays for the 2-D motor cross-section.

    iq, id_ inject stator currents (Amps) via dq-transform per slot.

    maps=True additionally returns a dict of the intermediate fields that are
    otherwise thrown away — needed by the ML surrogate encoder
    (``physics_surrogate/data/encode2d.py``), which must not re-implement this
    rasterisation (a second implementation would silently drift from this one):

      ``iron`` / ``magnet`` / ``air`` : bool (N,N) material masks, derived from the
          FINAL ``mu`` (so the air-gap carve below is already reflected — exactly the
          same classification the rest of this module uses, cf. ``_saturate_field``).
      ``Mx`` / ``My`` : float32 (N,N) magnetisation vector field. NOTE only its curl
          (``∂My/∂x − ∂Mx/∂y``) survives into ``J``, so the magnet polarity/direction
          is NOT recoverable from the regular return values — that is the main reason
          this switch exists.
      ``j_amp`` : the amplitude scale of Mx/My (``6000/N``, i.e. grid-dependent);
          divide by it for a unit-magnetisation field instead of hardcoding it.

    Known raster quirk (PRE-EXISTING, do not "fix" here — it would change the field):
    ``Mx/My`` can be non-zero on a few pixels that the masks classify as AIR. The
    obround end cap of a magnet drawn later (``mu[cap_air] = 1.0``) overwrites the mu of
    a magnet drawn earlier where multi-layer pockets touch, while the accumulated
    magnetisation of the earlier magnet stays. Measured ~1 % of magnetised pixels for a
    3-layer V-IPM, 0 % for surface/PMa-SynRM topologies. The encoder must therefore not
    assume ``M != 0 ⇒ magnet``.

    The default return signature is unchanged (4-tuple), so every existing caller is
    unaffected; gated by ``smoke_test.py`` + ``test_fdm_golden.py``.
    """
    # Air domain: pad 25 % beyond the stator OD so the outer Dirichlet boundary
    # (A=0) sits well clear of the iron — keeps the external/leakage field lines
    # from being squared off against a too-tight box (boundary artefact). The cost
    # is ~14 % coarser machine features per N; raise N for a sharp air gap.
    maxD   = geom["statorOD"] * AIR_DOMAIN_FACTOR
    sc     = N / maxD          # px / mm
    ctr    = N / 2

    ix = np.arange(N, dtype=np.float32) - ctr
    X, Y = np.meshgrid(ix, ix)
    R = np.hypot(X, Y)

    r_so = (geom["statorOD"] / 2) * sc
    r_si = (geom["statorID"] / 2) * sc
    r_ro = (geom["rotorOD"]  / 2) * sc
    r_sh = (geom["shaftD"]   / 2) * sc

    mu = np.ones((N, N), dtype=np.float32)
    J  = np.zeros((N, N), dtype=np.float32)

    # Iron rings: stator, rotor, and the (steel) shaft. A hollow shaft bore is
    # carved back out as air so the field routes differently around it.
    mu[(R >= r_si) & (R <= r_so)] = MU_R_IRON
    mu[(R >= r_sh) & (R <= r_ro)] = MU_R_IRON
    mu[R <= r_sh] = MU_R_IRON                       # solid (steel) shaft
    r_bore = (geom.get("shaftBoreD", 0) / 2) * sc
    if r_bore > 0:
        mu[R <= r_bore] = 1.0                       # hollow-shaft bore (air)

    # Balance-disc bolt holes (optional): symmetric through-holes in the rotor iron,
    # count = pole number, on a pitch circle (Ø/offset adjustable). They rotate WITH
    # the rotor (rotor_angle), so the FDM field "sees" them just like the structural
    # FEM does — modelled as air flux barriers (the steel bolt + clearance gap carry
    # little flux at this scale). Mirrors the FreeCAD/2D/canvas hole geometry.
    if bool(geom.get("genBalanceBolts", False)):
        _thr_d = {"M4": 4.0, "M5": 5.0, "M6": 6.0, "M8": 8.0, "M10": 10.0,
                  "M12": 12.0, "M16": 16.0, "M20": 20.0}
        _bnom  = _thr_d.get(str(geom.get("balanceBoltThread", "M6")).upper(), 6.0)
        _bhr   = ((_bnom + 0.4) / 2.0) * sc                 # clearance hole radius [px]
        _bcd   = float(geom.get("balanceBoltCircleD", 0) or 0)
        _bpcr  = (_bcd / 2.0 if _bcd > 0
                  else geom["shaftD"] / 2 + (geom["rotorOD"] / 2 - geom["shaftD"] / 2) * 0.5) * sc
        _boff  = math.radians(float(geom.get("balanceBoltOffsetDeg", 0)))
        _nb    = max(2, int(geom["p"]) * 2)
        for _i in range(_nb):
            _a  = _boff + rotor_angle + _i * 2 * math.pi / _nb
            _hx = _bpcr * math.cos(_a)
            _hy = _bpcr * math.sin(_a)
            mu[((X - _hx) ** 2 + (Y - _hy) ** 2) <= _bhr ** 2] = 1.0

    # Flux-barrier radial slots (optional): air slots in the rotor iron, q-axis
    # (between poles) and/or d-axis (pole centre). One per pole each, rotating WITH
    # the rotor so the field "sees" them like the FEM/CAD. Mirrors the FreeCAD slots.
    if bool(geom.get("genFluxBarrierQ", False)) or bool(geom.get("genFluxBarrierD", False)):
        _poles = int(geom["p"]) * 2
        _fbw   = max(0.5, min(40.0, float(geom.get("fluxBarrierWidth", 3.0)))) * sc
        _fbd   = max(1.0, min(120.0, float(geom.get("fluxBarrierDepth", 10.0)))) * sc
        _r_out = r_ro - 2.0 * sc                        # bridge below the OD
        _r_in  = max(r_sh + 1.0 * sc, _r_out - _fbd)
        _angs  = []
        if bool(geom.get("genFluxBarrierD", False)):
            _angs += [rotor_angle + i * 2 * math.pi / _poles for i in range(_poles)]
        if bool(geom.get("genFluxBarrierQ", False)):
            _angs += [rotor_angle + (i + 0.5) * 2 * math.pi / _poles for i in range(_poles)]
        _Th_fb = np.arctan2(Y, X)
        for _a in _angs:
            _dth = np.abs(((_Th_fb - _a + math.pi) % (2 * math.pi)) - math.pi)
            # tangential half-width w/2 → angular half-width (w/2)/r; band in radius
            _slot = (R >= _r_in) & (R <= _r_out) & (R * _dth <= _fbw / 2.0)
            mu[_slot] = 1.0

    # Custom (designer) flux barriers: free-form polylines in the pole-local frame,
    # replicated per pole + rotating with the rotor. Each barrier = a thick polyline
    # (capsule), carved as air. Mirrors the FreeCAD custom-barrier solids.
    _cbars = geom.get("customBarriers") or []
    if _cbars:
        _poles_c = int(geom["p"]) * 2
        for _p in range(_poles_c):
            _pa = _p * 2 * math.pi / _poles_c + rotor_angle
            _ca, _sa = math.cos(_pa), math.sin(_pa)
            for _bar in _cbars:
                _pts = _bar.get("pts") or []
                _w   = max(0.5, float(_bar.get("width", 3.0))) * sc / 2.0   # half-width px
                _gp  = [((px * _ca - py * _sa) * sc, (px * _sa + py * _ca) * sc)
                        for px, py in _pts]
                for _i in range(len(_gp) - 1):
                    _ax, _ay = _gp[_i]; _bx, _by = _gp[_i + 1]
                    _dx, _dy = _bx - _ax, _by - _ay
                    _ll = _dx * _dx + _dy * _dy
                    if _ll < 1e-9:
                        continue
                    _t = np.clip(((X - _ax) * _dx + (Y - _ay) * _dy) / _ll, 0.0, 1.0)
                    _cx = _ax + _t * _dx; _cy = _ay + _t * _dy
                    mu[((X - _cx) ** 2 + (Y - _cy) ** 2) <= _w * _w] = 1.0

    # Stator slots (air) + winding currents (dq-modulated by rotor angle)
    n_slots    = int(geom["slots"])
    p_pairs    = int(geom["p"])
    slot_d_px  = geom["slotDepth"] * sc
    dtheta_s   = 2 * math.pi / n_slots
    sw         = dtheta_s * 0.5 / 2           # half angular width of slot
    Th = np.arctan2(Y, X)

    # IQ_REF=2.0 gives ~50 % stator-to-magnet J ratio at rated 800 A with converged FDM.
    # (Old IQ_REF=7 was calibrated for the diverging float32 solver — now invalid.)
    IQ_REF = 2.0
    J_slot_scale = 5.0 / N
    has_current = (abs(iq) + abs(id_)) > 0.1

    for s in range(n_slots):
        ang  = s * dtheta_s
        diff = np.abs(((Th - ang + math.pi) % (2 * math.pi)) - math.pi)
        mask = diff < sw
        mask &= (R >= r_si) & (R <= r_si + slot_d_px)
        mu[mask] = 1.0

        if has_current:
            elAng = ang * p_pairs
            cur = (id_ * math.cos(elAng - rotor_angle * p_pairs)
                   - iq * math.sin(elAng - rotor_angle * p_pairs)) / IQ_REF
            J[mask] += cur * J_slot_scale

    # ── Der Laeufer einer Maschine OHNE Magnete ──────────────────────────
    #
    # Bis zum 20.09.2026 baute dieser Rasterer fuer JEDE Bauart denselben
    # PM-Laeufer -- Ziffer fuer Ziffer. Gemessen an einem Schenkelpollaeufer
    # (2p = 8, Polbedeckung 0,55): 2,2 % Luft im Laeuferring, wo 45 % hin
    # gehoeren, dazu 1224 Magnetzellen, die die Maschine gar nicht hat. Der
    # Reluktanzunterschied -- der die Bauart AUSMACHT -- fehlte vollstaendig.
    # Die Pipeline weist die Feldstufe fuer diese Arten zwar ab
    # (`_gate_maschinenart`), aber jeder andere Weg in denselben Loeser tut
    # das nicht: `feldbild`, `ema_welle.pruefen`, `ema_optimize._eval_geom`
    # (und damit Zielwertsuche, Parameterstudie, Vorauswahl), der Handy-Pfad.
    #
    # Gezeichnet wird deshalb aus DERSELBEN Quelle wie die Leinwand:
    # `ema_laeuferbild.teile` liefert die Teile, `rastere` stempelt alles
    # Unmagnetische heraus. Damit koennen Bild und Feld nicht auseinander
    # laufen -- sie lesen dieselbe Funktion.
    _laeufer_teile = None
    try:
        import ema_maschinenart as _MAv
        if not _MAv.hole(_MAv.art_code(geom)).hat_magnete:
            import ema_laeuferbild as _LBv
            _erg_lb = _LBv.teile(geom, float(geom.get("axialLen") or 80.0))
            _laeufer_teile = _erg_lb.get("teile") or []
    except Exception:                                        # noqa: BLE001
        _laeufer_teile = None                # lieber der alte Weg als gar keiner

    if _laeufer_teile:
        # Eine halbe Zelle Abtastschritt, wie im JS -- in MILLIMETERN, weil die
        # Teile in mm kommen.
        _schritt_mm = 0.5 / max(sc, 1e-9)
        _zellen = []

        # **Was spaeter in der Liste steht, gewinnt** -- genau wie in
        # `ema_laeufer.zeichne`, das die Teile der Reihe nach uebermalt. Bis
        # zum 20.09.2026 stempelte der Rasterer NUR das Unmagnetische, damit
        # gewann dort immer die Luft, waehrend im Bild der Pol gewann: zwei
        # Laeufer aus einer Quelle. Mit der Reihenfolge als Regel ist eine
        # Ueberlappung harmlos statt eine Fehlerquelle, und das Bild kann dem
        # Feld nicht mehr widersprechen.
        _mu_zelle = [1.0]

        def _setz_mu(xmm, ymm):
            _i = int(ctr + xmm * sc)
            _j = int(ctr + ymm * sc)
            if 0 <= _i < N and 0 <= _j < N:
                mu[_j, _i] = _mu_zelle[0]

        def _sammle(xmm, ymm):
            _i = int(ctr + xmm * sc)
            _j = int(ctr + ymm * sc)
            if 0 <= _i < N and 0 <= _j < N:
                _zellen.append((_j, _i))

        import ema_laeuferbild as _LBv2
        for _t in _laeufer_teile:
            _unmag = str(_t.get("rolle")) in _LBv2.UNMAGNETISCH
            _mu_zelle[0] = 1.0 if _unmag else MU_R_IRON
            _zellen = []
            _LBv2._stempel(_t, _setz_mu, _schritt_mm, rotor_angle, _sammle)
            # Die EINGEPRAEGTE Durchflutung der Erregerspule. Sie ist
            # Gleichstrom und damit magnetostatisch exakt darstellbar -- anders
            # als der Kaefig, der ein zeitabhaengiges Feld braucht und deshalb
            # ueber `feld2d` (Elmer, harmonisch) laeuft.
            _f = float(_t.get("durchflutung_A") or 0.0) if _unmag else 0.0
            if _f and _zellen:
                _je = _f / float(len(_zellen)) * (J_SPULE_SKALA / N)
                for _jz, _iz in _zellen:
                    J[_jz, _iz] += _je

    # Magnets – permanent magnet modelled via numerical curl of M.
    # Standard 2-D FEM approach: J_z_eq = ∂My/∂x − ∂Mx/∂y where M = amp·t̂
    # inside the magnet and 0 outside.  The finite-difference gradient at the
    # boundary pixels automatically produces the correct surface-current term
    # without point-source artefacts.
    poles    = int(geom["p"]) * 2
    # Eine Bauart ohne Magnete bekommt keine. `magnet_legs` fragt die
    # Maschinenart NICHT (es ist die Magnetgeometrie, nicht die Maschine) und
    # lieferte deshalb auch fuer ASM, SynRM, EESM und GSM Schenkel.
    legs = [] if _laeufer_teile else magnet_legs(geom)[0]

    J_amp  = 6000.0 / N
    Mx_acc = np.zeros((N, N), dtype=np.float32)
    My_acc = np.zeros((N, N), dtype=np.float32)

    for p_i in range(poles):
        pole_ang = p_i * (2 * math.pi / poles) + rotor_angle
        sign     = 1 if p_i % 2 == 0 else -1
        cp, sp   = math.cos(pole_ang), math.sin(pole_ang)

        for lg in legs:
            long_ang = pole_ang + lg.tilt
            lx = math.cos(long_ang); ly = math.sin(long_ang)

            # Magnetisation direction (global frame) by mode.
            if lg.mag_mode == "tangential":
                mdx, mdy = -sp, cp                       # tangential at pole
            elif lg.mag_mode == "radial":
                base = pole_ang + lg.mag_rot
                mdx, mdy = math.cos(base), math.sin(base)
            else:                                         # "perp": perp. to long axis
                mdx, mdy = -ly, lx
            # Optional 90° re-orientation: rotate the magnetisation vector so the
            # SHORT magnet side carries the poles instead of the long side
            # (UI magOrient="longitudinal"). Mirrored 1:1 in ema.html stepPhysics.
            if geom.get("magOrient") == "longitudinal":
                mdx, mdy = -mdy, mdx

            cap_air = None
            if lg.placement == "surface":
                # Annular shell wedge on the rotor OD; length = arc length [mm],
                # offset = tangential arc-length shift of the segment centre.
                magH_px = lg.thickness * sc
                center_ang = pole_ang + lg.offset / (geom["rotorOD"] / 2)
                half_arc = (lg.length / 2) / (geom["rotorOD"] / 2)
                dth = np.abs(((Th - center_ang + math.pi) % (2 * math.pi)) - math.pi)
                # surface magnets occupy the OUTER rotor band (inside the OD)
                in_mag = (R >= r_ro - magH_px) & (R <= r_ro) & (dth <= half_arc)
            else:
                # Straight rectangular magnet. "interior" adds semicircular AIR end
                # caps (obround pocket flux barriers); "surface_flat" (Halbach flat
                # tile) is the bare rectangle, no caps/pocket.
                sx_g = lg.r_pos * sc * cp - lg.offset * sc * sp
                sy_g = lg.r_pos * sc * sp + lg.offset * sc * cp
                magW_px = lg.length * sc
                magH_px = lg.thickness * sc
                r_cap = magH_px / 2
                dx = X - sx_g;  dy = Y - sy_g
                l_c = dx * lx + dy * ly
                t_c = dx * (-ly) + dy * lx
                in_mag = (l_c >= 0) & (l_c <= magW_px) & (np.abs(t_c) <= magH_px / 2)
                if lg.placement == "interior":
                    cap_air = (((l_c < 0) & (l_c ** 2 + t_c ** 2 <= r_cap ** 2)) |
                               ((l_c > magW_px) & ((l_c - magW_px) ** 2 + t_c ** 2 <= r_cap ** 2)))

            if cap_air is not None:
                mu[cap_air] = 1.0                # air flux barrier (set before magnet)
            mu[in_mag] = MU_R_MAG
            amp = J_amp * sign * lg.mag_sign
            Mx_acc[in_mag] += amp * mdx
            My_acc[in_mag] += amp * mdy

    # J_z = curl(M) = ∂My/∂x − ∂Mx/∂y  (central differences, no wrap-around)
    dMy_dx = np.zeros((N, N), dtype=np.float32)
    dMy_dx[:, 1:-1] = (My_acc[:, 2:] - My_acc[:, :-2]) * 0.5
    dMy_dx[:,  0]   =  My_acc[:,  1] - My_acc[:,  0]
    dMy_dx[:, -1]   =  My_acc[:, -1] - My_acc[:, -2]

    dMx_dy = np.zeros((N, N), dtype=np.float32)
    dMx_dy[1:-1, :] = (Mx_acc[2:, :] - Mx_acc[:-2, :]) * 0.5
    dMx_dy[ 0,  :]  =  Mx_acc[ 1, :] - Mx_acc[ 0, :]
    dMx_dy[-1,  :]  =  Mx_acc[-1, :] - Mx_acc[-2, :]

    J += dMy_dx - dMx_dy

    # Resolve the air gap (see AIRGAP_MIN_PX): open a clean air band of width
    # max(physical gap, AIRGAP_MIN_PX) just BELOW the stator bore by removing the
    # rotor-rim IRON there (magnets / slot air kept — iron-only mask).  The stator
    # iron at r_si is deliberately left intact so its boundary condition keeps the
    # radial component dominant.  Bei genuegend feinem Netz ist der wirkliche Spalt
    # schon breiter als vier Pixel und hier passiert NICHTS -- die gezeichnete
    # Maschine wird dann auch gerechnet.
    band_px = max(r_si - r_ro, AIRGAP_MIN_PX)
    ring = (R >= r_si - band_px) & (R < r_si) & (mu >= MU_R_IRON - 1e-3)
    mu[ring] = 1.0

    if maps:
        # Material classification from the final mu (1.0 air / MU_R_MAG magnet /
        # MU_R_IRON iron). Tolerance bands rather than == so a future float32 mu value
        # cannot silently fall out of a class.
        m_iron = mu >= MU_R_IRON - 1e-3
        m_mag  = (mu > 1.0 + 1e-3) & ~m_iron
        return mu, J, sc, ctr, {
            "iron":   m_iron,
            "magnet": m_mag,
            "air":    ~(m_iron | m_mag),
            "Mx":     Mx_acc,
            "My":     My_acc,
            "j_amp":  J_amp,
        }

    return mu, J, sc, ctr


# ── FDM solver ────────────────────────────────────────────────────────────────

def _build_fv_matrix(mu: np.ndarray, periodisch_x: bool = False):
    """Assemble the variable-ν Poisson operator −∇·(ν∇A) on a uniform grid.

    Finite-volume 5-point stencil with harmonic-mean face conductivities
    (ν = 1/µ), Dirichlet A = 0 on the outer boundary (the rasteriser leaves a
    10 % air margin, so A→0 there is physical).  Returns the symmetric positive-
    definite matrix over the interior unknowns plus the interior mask.  A global
    scale factor (the omitted h²) is irrelevant — the caller calibrates the
    air-gap peak to the analytical value, so only the field *pattern* matters.

    **`periodisch_x` (16.10.2026) — nur der Axialfluss braucht es.**  Dort ist
    das Fenster ein abgewickelter Zylinderschnitt über ganzzahlig vielen
    Polteilungen, also in x **wirklich periodisch**: die linke und die rechte
    Spalte sind Nachbarn.  Dirichlet A = 0 dort erzwingt stattdessen
    B_x = 0 — und genau an der Polgrenze ist der Umfangsfluss im Joch am
    größten.  Gemessen kostete das (mit dichtem Rand) 11,8 % Schwankung der
    Grundwelle über eine Läuferdrehung und 7,4 % über die Fensterbreite; mit
    Periodizität bleibt davon die Nutung übrig.  Siehe ``BEFUNDE.md``,
    16.10.2026.

    Umgesetzt wird es durch die Maske: in x zählen ALLE Spalten als Unbekannte,
    und das `np.roll` unten verbindet die letzte mit der ersten — es wickelt
    ohnehin um, bisher war nur die Maske davor.  In y bleibt Dirichlet, und das
    hält das System positiv definit (ohne eine festgehaltene Kante wäre A nur
    bis auf eine Konstante bestimmt).  Vorgabe aus: der Radialpfad rechnet
    Ziffer für Ziffer weiter wie bisher (``test_fdm_golden.py``).
    """
    N  = mu.shape[0]
    nu = 1.0 / mu.astype(np.float64)
    interior = np.zeros((N, N), bool)
    if periodisch_x:
        interior[1:-1, :] = True
    else:
        interior[1:-1, 1:-1] = True
    nint = int(interior.sum())
    cid = -np.ones((N, N), dtype=np.int64)
    cid[interior] = np.arange(nint)

    diag = np.zeros((N, N))
    rows, cols, vals = [], [], []
    for di, dj in ((0, 1), (0, -1), (1, 0), (-1, 0)):
        nb     = np.roll(nu,       (-di, -dj), (0, 1))
        f      = 2.0 * nu * nb / (nu + nb)            # harmonic-mean face ν
        nb_int = np.roll(interior, (-di, -dj), (0, 1))
        nb_id  = np.roll(cid,      (-di, -dj), (0, 1))
        diag  += np.where(interior, f, 0.0)           # every face adds to its diag
        m = interior & nb_int                         # off-diagonals: interior↔interior
        rows.append(cid[m]); cols.append(nb_id[m]); vals.append(-f[m])
    rows.append(cid[interior]); cols.append(cid[interior]); vals.append(diag[interior])
    M = _sp.csc_matrix((np.concatenate(vals),
                        (np.concatenate(rows), np.concatenate(cols))),
                       shape=(nint, nint))
    return M, interior


def _solve_fdm(mu: np.ndarray, J: np.ndarray, iters: int | None = None,
               cache: bool = True, periodisch_x: bool = False) -> np.ndarray:
    """Solve ∇·(ν∇A) = −J exactly via a cached direct sparse factorisation.

    SuperLU factorises −∇·(ν∇A) once per permeability map and back-substitutes
    for the RHS J.  This converges in one shot at any grid size (no iteration-
    count tuning), so the air gap and stator teeth resolve cleanly at high N —
    e.g. N=600 factors in ~3 s, each subsequent same-geometry solve in <0.1 s.
    Falls back to the iterative defect-correction SOR if SciPy is unavailable.
    The `iters` argument is accepted for backwards compatibility and ignored
    by the direct path.

    `periodisch_x` reicht die periodische Seitenbedingung an
    `_build_fv_matrix` durch (Axialfluss, s. dort).  Sie geht in den
    Cache-Schlüssel ein — dasselbe `mu` periodisch und nicht periodisch sind
    zwei verschiedene Faktorisierungen, und ein gemeinsamer Schlüssel gäbe
    stillschweigend die falsche zurück.

    `cache=False` factorises without storing the result — for a `mu` that cannot
    recur by construction (the saturation fixed-point's intermediates), where
    caching only evicts entries that would have been reused.
    """
    if not _HAVE_SCIPY:
        return _solve_fdm_sor(mu, J, iters if iters is not None else 180)

    N   = mu.shape[0]
    if N > _DIRECT_N_MAX:
        if _HAVE_PYAMG:
            return _solve_fdm_amg(mu, J)
        raise MemoryError(
            f"Gitter N={N} überschreitet das Limit des direkten Solvers "
            f"({_DIRECT_N_MAX}); für höhere Auflösung wird pyamg benötigt "
            f"(pip install pyamg).")

    key = (N, hash(mu.tobytes()), periodisch_x) if cache else None
    cached = _LU_CACHE.get(key) if cache else None
    if cached is None:
        M, interior = _build_fv_matrix(mu, periodisch_x)
        lu = _spla.splu(M)
        if cache:
            _LU_CACHE[key] = (lu, interior)
            _evict_lu()
    else:
        lu, interior = cached
        _LU_CACHE.move_to_end(key)

    A = np.zeros((N, N), dtype=np.float64)
    A[interior] = lu.solve(J.astype(np.float64)[interior])
    return A


def _solve_fdm_amg(mu: np.ndarray, J: np.ndarray) -> np.ndarray:
    """Solve ∇·(ν∇A) = −J via CG-accelerated algebraic multigrid (pyamg).

    For very high resolution (N > _DIRECT_N_MAX) the direct splu factorisation
    needs tens of GB.  AMG solves the same SPD interior operator from
    `_build_fv_matrix` in ~O(M) memory.  The multigrid hierarchy depends only on
    µ (geometry + rotor angle), so it is cached by (N, hash(mu)) — like the LU
    cache — and reused across all current/load steps at the same rotor position;
    a cache hit costs just the cheap CG solve.  Pure CG stalls on the µ=500 iron
    jump, so smoothed-aggregation AMG (with a Ruge-Stüben fallback) is used.
    """
    N   = mu.shape[0]
    key = (N, hash(mu.tobytes()))
    cached = _AMG_CACHE.get(key)
    if cached is None:
        M, interior = _build_fv_matrix(mu)
        ml = pyamg.smoothed_aggregation_solver(M, max_coarse=2000)
        _AMG_CACHE[key] = (ml, interior, M)
        if len(_AMG_CACHE) > _AMG_CACHE_MAX:
            _AMG_CACHE.popitem(last=False)
    else:
        ml, interior, M = cached
        _AMG_CACHE.move_to_end(key)

    b   = J.astype(np.float64)[interior]
    res = []
    x   = ml.solve(b, tol=1e-8, accel="cg", maxiter=300, residuals=res)

    # Fall back to Ruge-Stüben (more robust on hard coefficient jumps) if the
    # smoothed-aggregation cycle failed to reduce the residual enough.
    if len(res) >= 2 and res[0] > 0 and res[-1] / res[0] > 1e-4:
        ml2 = pyamg.ruge_stuben_solver(M, max_coarse=2000)
        res2 = []
        x2 = ml2.solve(b, tol=1e-8, accel="cg", maxiter=300, residuals=res2)
        if len(res2) >= 2 and res2[0] > 0 and res2[-1] / res2[0] < res[-1] / res[0]:
            ml, x, res = ml2, x2, res2
            _AMG_CACHE[key] = (ml, interior, M)
        if len(res) >= 2 and res[0] > 0 and res[-1] / res[0] > 1e-4:
            print(f"WARN: AMG-Solver konvergierte nur auf "
                  f"{res[-1] / res[0]:.1e} relativ (N={N})")

    A = np.zeros((N, N), dtype=np.float64)
    A[interior] = x
    return A


def _solve_fdm_sor(mu: np.ndarray, J: np.ndarray, iters: int = 180) -> np.ndarray:
    """Solve ∇(ν∇A) = −J via defect-correction: fast uniform SOR + outer ∇ν·∇A fix.

    WHY THE PREVIOUS APPROACH WAS WRONG:
    The old code solved ∇²A = −µJ (uniform Laplacian, coefficient 0.25 everywhere).
    That is only correct for constant µ.  With variable µ, field lines spread equally
    through iron and air — the permeability has no guiding effect on the topology.

    THE CORRECT EQUATION:  ∇(ν∇A) = −J  where  ν = 1/µ
    Expanding:  ν·∇²A + (∇ν)·(∇A) = −J
    →           ∇²A = −µJ − µ·(∇ν)·(∇A)          [defect-correction form]
                     = −µJ + (∇ log µ)·(∇A)

    SOLVER STRATEGY (defect-correction outer loop):
    Each outer step:
      1. Compute correction f = (∇ log µ)·(∇A) from current A.
      2. Run `inner` steps of fast uniform Red-Black SOR on ∇²A = −µJ + f.
    The inner SOR uses the uniform stencil (ω~1.65, fast convergence), while the
    outer loop drives the solution towards the correct variable-µ result.
    With µ-contrast ~500, 6 outer iterations of 30 inner steps (=180 total inner)
    converge to N/S pole asymmetry < 8 % — far better than a pure variable-ν SOR
    which needs thousands of iterations for the same accuracy.

    HOW THIS CHANNELS FLUX:
    (∇ log µ)·(∇A) is large only at iron–air interfaces (sharp µ jump).  The
    correction bends A contours so they follow iron paths, recreating the physical
    effect that high-µ iron is a preferential path for magnetic flux.  Field lines
    will be dense in the air gap and sparse outside the stator, as expected.
    """
    N     = mu.shape[0]
    mu64  = mu.astype(np.float64)
    J64   = J.astype(np.float64)
    sor   = 1.65                 # can stay high — inner problem is uniform Laplacian
    outer = 3                    # 3 outer corrections is optimal (more degrades quality)
    inner = max(40, iters // outer)  # spread iters evenly, at least 40 inner per step

    # log µ for gradient computation (clamped to avoid log(0))
    log_mu = np.log(np.clip(mu64, 1e-6, None))

    # Red-Black masks
    ii, jj = np.meshgrid(np.arange(N), np.arange(N), indexing='ij')
    red = ((ii + jj) % 2 == 0)
    blk = ~red

    src_base = mu64 * J64   # −∇²A without correction term
    A = np.zeros((N, N), dtype=np.float64)

    for _outer in range(outer):
        # ── Step 1: compute defect correction from current A ──────────────────
        # (∇ log µ)·(∇A)  — central differences, zero-padded at borders
        dlogmu_dx = np.gradient(log_mu, axis=1)
        dlogmu_dy = np.gradient(log_mu, axis=0)
        dA_dx     = np.gradient(A, axis=1)
        dA_dy     = np.gradient(A, axis=0)
        correction = dlogmu_dx * dA_dx + dlogmu_dy * dA_dy
        src = src_base - correction    # effective RHS for uniform Laplacian

        # ── Step 2: inner uniform Red-Black SOR ───────────────────────────────
        for _ in range(inner):
            nb  = (np.roll(A,  1, 0) + np.roll(A, -1, 0) +
                   np.roll(A,  1, 1) + np.roll(A, -1, 1))
            tgt = (nb + src) * 0.25
            A[red] += sor * (tgt[red] - A[red])
            A[0, :] = A[-1, :] = A[:, 0] = A[:, -1] = 0.0

            nb  = (np.roll(A,  1, 0) + np.roll(A, -1, 0) +
                   np.roll(A,  1, 1) + np.roll(A, -1, 1))
            tgt = (nb + src) * 0.25
            A[blk] += sor * (tgt[blk] - A[blk])
            A[0, :] = A[-1, :] = A[:, 0] = A[:, -1] = 0.0

    return A


# ── air-gap sampling ──────────────────────────────────────────────────────────

def _circ_smooth(sig, win):
    """Periodic (wrap-around) boxcar average — used to de-spike air-gap profiles."""
    if win <= 1:
        return sig
    k   = np.ones(win) / win
    pad = np.concatenate([sig[-win:], sig, sig[:win]])
    return np.convolve(pad, k, mode="same")[win:-win]


def _interp2(arr, xf, yf):
    N  = arr.shape[0]
    x0 = np.floor(xf).astype(int).clip(0, N - 2)
    y0 = np.floor(yf).astype(int).clip(0, N - 2)
    fx = xf - x0;  fy = yf - y0
    return (arr[y0, x0]   * (1-fy)*(1-fx) + arr[y0+1, x0]   * fy*(1-fx) +
            arr[y0, x0+1] * (1-fy)*fx     + arr[y0+1, x0+1] * fy*fx)


def _material_labels(mu):
    """Coarse material class per cell from the LINEAR mu (0 air, 1 magnet, 2 iron).

    Must be fed the base mu from ``_rasterise`` — after the nonlinear pass the iron
    mu is a continuum and the classes would smear.
    """
    lbl = np.zeros(np.shape(mu), dtype=np.int8)
    mu  = np.asarray(mu)
    lbl[mu > 1.0 + 1e-6]        = 1
    lbl[mu >= MU_R_IRON - 1e-3] = 2
    return lbl


def _curl_a(A, lbl=None):
    """B = curl A = (∂A/∂y, −∂A/∂x) on the pixel grid, in A/pixel.

    With ``lbl`` given the difference stencil is **material aware**: it never spans
    a material change.  That is not cosmetic.  Only the NORMAL component of B is
    continuous across an iron/air or magnet/iron interface — the tangential one
    jumps by the mu ratio (up to 500), and the equivalent magnet surface current
    ``J = ∇×M`` sits exactly in those boundary cells.  A central difference there
    averages two physically different fields across a genuine discontinuity and
    returns a value belonging to neither.  Measured on the delta IPM at N=512
    (saturated pass): boundary cells read 2.14 T median / 14.0 T max against
    0.86 T median / 2.91 T max three cells in — the inflation was the stencil, not
    the field.  One-sided differencing from INSIDE the material gives the field of
    that material, which is what a per-cell |B| map is supposed to show.

    Cells whose neighbours on both sides are foreign (isolated 1-px slivers) keep
    the plain central difference — there is no in-material stencil to use, and they
    are rare (<0.2 % of iron at N=512).
    """
    if lbl is None:
        return np.gradient(A, axis=0), -np.gradient(A, axis=1)

    def _d(axis):
        df   = np.diff(A, axis=axis)                  # F[i+1] − F[i]
        same = np.diff(lbl, axis=axis) == 0
        lo   = [slice(None)] * A.ndim; lo[axis] = slice(0, -1)
        hi   = [slice(None)] * A.ndim; hi[axis] = slice(1, None)
        lo, hi = tuple(lo), tuple(hi)
        fwd = np.zeros_like(A); vf = np.zeros(A.shape, bool)
        bwd = np.zeros_like(A); vb = np.zeros(A.shape, bool)
        fwd[lo] = df; vf[lo] = same                   # forward diff lives at i
        bwd[hi] = df; vb[hi] = same                   # backward diff lives at i+1
        ctr = 0.5 * (fwd + bwd)                       # == np.gradient in the interior
        return np.where(vf & vb, ctr, np.where(vf, fwd, np.where(vb, bwd, ctr)))

    return _d(0), -_d(1)


# Wie breit das aufgeloeste Luftband beim letzten Abtasten war und ob der
# Bt-Fit lief. Eine Modulvariable und kein sechster Rueckgabewert: ``_sample_airgap``
# hat vier Aufrufer, und fuenf davon interessiert nur Br.
_AIRGAP_BAND_PX = [0.0, 0.0]


def _sample_airgap(A, geom, sc, ctr, N, mu=None):
    """Air-gap radial/tangential flux profile + the full-grid Cartesian B arrays.

    The 1-D gap profile is taken DIRECTLY from the vector potential on the gap
    circle, not from the Cartesian gradient projected onto (r̂, t̂).  Projecting
    np.gradient(A) at the gap centre is corrupted by the staircase approximation
    of the round iron rim on the square grid: the local surface normal alternates
    between x̂ and ŷ, so a near-radial field leaks a large SPURIOUS tangential
    component (this made the plotted B_t dominate B_r — physically impossible).

    Instead:
      • Br = (1/r)·∂A/∂θ  — a derivative ALONG the smooth gap circle, so it never
        crosses the staircased rim → immune to that artefact.
      • Bt = −∂A/∂r       — sampled with a stencil kept inside the *resolved* air
        band (the rasteriser guarantees ≥ AIRGAP_MIN_PX cells of air at the gap).
    Both get a sub-slot-pitch angular boxcar to remove residual per-pixel spikes.
    Units are A/pixel as before, so the downstream analytical calibration (peak →
    B_gap) is unchanged.
    """
    r_ro_px = (geom["rotorOD"]  / 2) * sc
    r_si_px = (geom["statorID"] / 2) * sc

    # Full-grid B = curl A for the field-magnitude heatmap + iso-A field lines.
    # Material-aware stencil when mu is known (see _curl_a); the air-gap profile
    # below does NOT use these arrays, so torque/EMF are untouched either way.
    Bx_arr, By_arr = _curl_a(A, _material_labels(mu) if mu is not None else None)

    n_th  = 720
    theta = np.linspace(0, 2 * math.pi, n_th, endpoint=False)
    def _A_on(r):
        return _interp2(A, ctr + r * np.cos(theta), ctr + r * np.sin(theta))

    # Evaluate the profile just INSIDE the stator bore (r_si − 1 px): there the
    # stator-iron boundary pins the tangential field small and the radial component
    # is the working flux.  Br = (1/r)·∂A/∂θ is a derivative ALONG the circle, so it
    # never crosses the staircased iron rim → robust at any resolution.
    r_ev   = r_si_px - 1.0
    A_ev   = _A_on(r_ev)
    Br     = np.gradient(A_ev, 2 * math.pi / n_th) / r_ev

    # Bt = −∂A/∂r.  A finite difference across the sub-pixel gap is meaningless, so
    # fit the air-gap field to angular harmonics on TWO circles inside the resolved
    # air band (the rasteriser guarantees ≥ AIRGAP_MIN_PX of air below the bore) and
    # evaluate the analytic derivative at r_ev — spike-free by construction.  In the
    # current-free gap A is harmonic: A_n(r) = a_n (r/r_ev)^n + b_n (r/r_ev)^{-n}, so
    # Bt_n = −(n/r_ev)(a_n − b_n).  Limit to physical orders (≤ ~2.5·slots); higher
    # orders are grid noise.  If the band is too thin to resolve (low/animation N),
    # the 2×2 system is singular and Bt falls back to ~0 (physically correct: the
    # iron pins it) rather than the old staircase garbage.
    band = max(r_si_px - r_ro_px, AIRGAP_MIN_PX)     # dieselbe Regel wie im Rasterer
    r_in  = r_si_px - band + 0.5
    r_out = r_si_px - 0.5
    Bt    = np.zeros(n_th)
    # Ob der Fit ueberhaupt stattgefunden hat, ist keine Nebensache: aus Bt faellt
    # das Maxwell-Moment, und ein Bt von exakt null ergibt ein Moment von exakt
    # null -- das sieht wie ein gerechnetes Ergebnis aus und ist keines. Der
    # Aufrufer bekommt es deshalb gesagt.
    bt_aufgeloest = bool(r_out - r_in > 1.5)
    _AIRGAP_BAND_PX[0] = float(r_out - r_in)
    _AIRGAP_BAND_PX[1] = float(bt_aufgeloest)
    if bt_aufgeloest:                                       # enough air to fit
        c_in  = np.fft.rfft(_A_on(r_in))
        c_out = np.fft.rfft(_A_on(r_out))
        n_max = min(len(c_in), int(2.5 * int(geom["slots"])) + 1)
        Bt_n  = np.zeros(len(c_in), dtype=complex)
        u_in, u_out = r_in / r_ev, r_out / r_ev
        for k in range(1, n_max):
            uip, uim = u_in ** k,  u_in ** -k
            uop, uom = u_out ** k, u_out ** -k
            det = uip * uom - uim * uop
            if abs(det) < 1e-9:
                continue
            a = (c_in[k] * uom - c_out[k] * uim) / det
            b = (c_out[k] * uip - c_in[k] * uop) / det
            Bt_n[k] = -(k / r_ev) * (a - b)
        Bt = np.fft.irfft(Bt_n, n_th)

    win = max(1, int(round(n_th * AIRGAP_SMOOTH_DEG / 360.0)))
    Br  = _circ_smooth(Br, win)
    Bt  = _circ_smooth(Bt, win)

    return Br, Bt, theta, Bx_arr, By_arr


# ── analytical estimates ──────────────────────────────────────────────────────

def _orient_factor(geom: dict) -> float:
    """Air-gap flux scaling for the magnet orientation toggle (``magOrient``).

    The useful radial air-gap flux scales with the radial component of the magnet
    magnetisation, |M·r̂|.  Rotating the magnetisation by 90°
    (``magOrient="longitudinal"``) changes that projection — e.g. for a perp-mode
    magnet from ∝|sin(tilt)| (long side N/S) to ∝|cos(tilt)| (short side N/S).
    This returns the ratio mean|M·r̂|_chosen / mean|M·r̂|_transverse, using the
    SAME per-mode magnetisation directions as ``_rasterise`` so the calibrated FDM
    field (which is otherwise pinned to the orientation-blind analytical B_gap)
    actually reflects the rotation.  ==1.0 for the default transverse orientation.
    """
    if geom.get("magOrient") != "longitudinal":
        return 1.0
    legs, _meta = magnet_legs(geom)
    cp, sp = 1.0, 0.0                       # representative pole at angle 0 (|·| only)
    num = den = 0.0
    for lg in legs:
        lx, ly = math.cos(lg.tilt), math.sin(lg.tilt)
        if lg.mag_mode == "tangential":
            mdx, mdy = -sp, cp
        elif lg.mag_mode == "radial":
            mdx, mdy = math.cos(lg.mag_rot), math.sin(lg.mag_rot)
        else:                                # "perp"
            mdx, mdy = -ly, lx
        den += abs(mdx * cp + mdy * sp)                 # transverse radial projection
        num += abs((-mdy) * cp + mdx * sp)              # rotated 90° (longitudinal)
    if den < 1e-6:                            # e.g. pure tangential (spoke) — leave as is
        return 1.0
    return num / den


def luftspalt_mm(geom: dict) -> float:
    """Luftspalt [mm], fuer BEIDE Bauformen -- und nie unter der Bandgrenze.

    Die Formel ``(statorID - rotorOD)/2`` stand hier neunmal. Sie ist nicht nur
    abgeschrieben, sie ist auch **nur fuer den Innenlaeufer richtig**: beim
    Aussenlaeufer liegt der Spalt zwischen ``statorOD`` und ``rotorID``, und die
    alte Formel kaeme dort negativ heraus -- oder, mit der Klemme, bei 0,3 mm.
    Eine Zahl, die nicht widerspricht.
    Die Klemme lag bis hierher bei **0,3 mm** und war damit hoeher als die
    untere Bandgrenze: ein ausdruecklich gewollter 0,15-mm-Spalt wurde
    stillschweigend als 0,3 mm gerechnet, und das Ergebnis widersprach nicht.
    Sie steht jetzt auf ``ema_grenzen.LUFTSPALT_MM[0]`` und kann damit nur noch
    greifen, wo das Tor ohnehin abgewiesen haette (Paarvergleich und Screening
    laufen ohne Tor, dort ist sie der numerische Boden).
    """
    import ema_grenzen
    import ema_fluss
    if ema_fluss.flussweg(geom) == "axial":
        # Axial ist der Spalt eine AXIALE Strecke und keine Differenz zweier
        # Radien -- die alte Formel ist dort nicht ungenau, sie meint eine andere
        # Groesse. Derselbe Fehlertyp wie beim Aussenlaeufer, nur eine Dimension
        # weiter: sie kaeme als halbe Differenz von statorID und rotorOD heraus,
        # also als Zahl ueber zwei Flaechen, die sich axial gar nicht
        # gegenueberstehen. Gefuehrt wird er als ``axialSpaltMm``.
        return max(float((geom or {}).get("axialSpaltMm", 0) or 1.0),
                   ema_grenzen.LUFTSPALT_MM[0])
    import ema_radien
    return max(ema_radien.radien(geom)["luftspalt_mm"], ema_grenzen.LUFTSPALT_MM[0])


def luftspalt_im_netz(geom: dict, N: int) -> dict:
    """Gezeichneter und im Raster wirklich vorhandener Luftspalt, in mm.

    Der Rasterer oeffnet ein Luftband von mindestens ``AIRGAP_MIN_PX`` Bildpunkten
    (sonst kann im Spalt nicht gerechnet werden) und nimmt dafuer Rotorrandeisen
    weg. Bei feinem Netz ist das ein Nullschritt; bei grobem nicht, und dann rechnet
    das Feld eine andere Maschine als die gezeichnete. Diese Funktion sagt, welche.
    """
    sc = N / (float(geom["statorOD"]) * AIR_DOMAIN_FACTOR)
    gezeichnet = (float(geom["statorID"]) - float(geom["rotorOD"])) / 2.0
    wirklich = max(gezeichnet, AIRGAP_MIN_PX / sc)
    return {
        "air_gap_drawn_mm":     round(gezeichnet, 4),
        "air_gap_effective_mm": round(wirklich, 4),
        "air_gap_widened":      wirklich > gezeichnet * 1.02,
        "air_gap_px":           round(gezeichnet * sc, 2),
    }


# Ersatzwert, wenn die EMK nicht bestimmbar ist. Bewusst eine Zahl mit Namen:
# eine nackte 5000.0 an drei Stellen liest sich wie ein gerechneter Wert.
ECKDREHZAHL_ERSATZ = 5000.0


def umrichter(geom: dict, rpm_max: float = 0.0) -> dict:
    """Die Umrichtergrenzen dieser Maschine -- klemmenseitig UND auf eine Windung.

    Aus ``geom``, mit den Modulvorgaben als Rueckfall:

    ``inverterVdc``   Zwischenkreisspannung [V] an den KLEMMEN
    ``inverterImax``  Strangstromamplitude [A_pk] an den KLEMMEN

    Die Windungszahl wird **nicht** hier noch einmal eingefuehrt -- sie steht schon
    in ``ema_wicklung.windungen`` (``turnsPerSlot``, ersatzweise
    ``conductorsPerSlot``), von wo auch Strangwiderstand und Kupfermasse sie lesen.
    Ein eigener Schluessel waere eine zweite Quelle fuer dieselbe Groesse.

    Warum die Umrechnung ueberhaupt noetig ist: das elektrische Modell rechnet
    durchweg mit **einer** Windung je Nut (``N_ph = slots/3`` in
    ``_analytical_Barm`` und ``estimate_dq_currents``); ``conductorsPerSlot`` geht in
    Kt, psi, Ld/Lq und das Kennfeld gar nicht ein. Bei fester Geometrie und festem
    Moment liegen die AMPEREWINDUNGEN fest, und die Windungszahl N tauscht Strom
    gegen Spannung: ``Kt ~ N``, ``i ~ 1/N``, ``u ~ N``. Ein Umrichter mit 24 V und
    200 A treibt dieselbe Maschine wie einer mit 800 V und 6 A -- nur die Wicklung
    ist eine andere. Ohne diese Umrechnung ist „24 V" in dieser Rechnung nicht
    darstellbar, und genau daran scheiterte der Roboterarm-Entwurf.

    **Worauf sich die Grenzen beziehen, sagt ``umrichterBezug``** und nicht ihr
    Wert. Vorgabe ``"einwindung"``: sie gelten bei EINER Windung je Nut -- die
    stillschweigende Annahme, mit der dieses Modul immer gerechnet hat, und der
    Grund, aus dem jede Altrechnung Ziffer fuer Ziffer dieselbe bleibt (die
    Oberflaeche sagt seit jeher „Stroeme wie Kt auf 1 Wdg/Nut bezogen").
    ``"wicklung"``: sie sind Klemmenwerte und werden mit der wirklichen
    Windungszahl umgerechnet.

    Das war zuerst anders geloest -- aus „weicht von der Vorgabe ab" wurde auf
    „ist eine wirkliche Klemme" geschlossen. Das brach sichtbar auf: in der
    Paarvergleichs-Stromachse lieferten 800 A weniger Moment als 400 A, weil
    ausgerechnet der Vorgabewert auf den anderen Bezug zurueckfiel. Ein Bezug, den
    man aus dem Zahlenwert erraet, ist keiner.

    Zurueck kommt beides, und die Unterscheidung ist der ganze Zweck:

    ``v_dc_V``/``i_max_A``     was am Umrichter steht
    ``v_dc_1t``/``i_max_1t``   dieselben Grenzen auf die eine Windung umgerechnet,
                               mit der Kt, psi_pm, Ld/Lq und das Kennfeld rechnen
    """
    import ema_wicklung

    g = geom or {}
    v_dc = float(g.get("inverterVdc") or 0.0) or INVERTER_V_DC
    i_max = float(g.get("inverterImax") or 0.0) or INVERTER_I_MAX

    # ── Mehrere Leistungselektroniken (A1..Ak, B1..Bk, C1..Ck) ───────────────
    #
    # `inverterVdc`/`inverterImax` sind die Werte EINES Moduls. Bei k Systemen
    # bekommt jedes 1/k der Leiter, also N/k Windungen; daraus folgt zwingend:
    # Flussverkettung je System psi/k -> Spannung je Modul E/k, waehrend die
    # Durchflutung sum(N_j*I_j) = k*(N/k)*I = N*I unveraendert bleibt. Von der
    # Maschine aus gesehen wirken k Module zu je V_Modul also wie EIN Umrichter
    # mit k*V_Modul bei demselben Strom.
    #
    # Mehr Module kaufen damit SPANNUNGSRESERVE (und Eckdrehzahl), nicht Strom
    # -- oder andersherum gelesen: billigere Niedervolt-Halbleiter fuer dieselbe
    # Maschine. Sie machen die Maschine NICHT staerker; die Amperewindungen
    # liegen durch Nut, Stromdichte und Kuehlung fest (s. ema_umrichter).
    #
    # Hier und nicht in einer zweiten Rechnung daneben: diese Funktion ist die
    # eine Quelle der Umrichtergrenzen, und die neun Module, die durch sie
    # hindurchlesen, erben die Aufteilung, ohne angefasst zu werden. k = 1 laesst
    # jede Altrechnung Ziffer fuer Ziffer gleich.
    try:
        _k = max(1, min(8, int(float(g.get("inverterAnzahl") or 1))))
    except (TypeError, ValueError):
        _k = 1
    v_dc *= _k

    # WORAUF sich die beiden Grenzen beziehen, wird gesagt und nicht aus ihrem Wert
    # erraten. Der erste Entwurf schloss aus „weicht von der Vorgabe ab" auf „ist
    # eine wirkliche Klemme" -- das brach in der Paarvergleichs-Stromachse sichtbar
    # auf: 800 A lieferten dort WENIGER Moment als 400 A, weil ausgerechnet der
    # Vorgabewert auf den anderen Bezug zurueckfiel. Innerhalb einer Achse muessen
    # alle Optionen dasselbe meinen.
    #
    #   "einwindung" (Vorgabe)  die Grenzen gelten bei EINER Windung je Nut -- die
    #                           stillschweigende Annahme, mit der dieses Modul immer
    #                           gerechnet hat. Jede Altrechnung bleibt damit gleich.
    #   "wicklung"              die Grenzen sind KLEMMENwerte und werden mit der
    #                           wirklichen Windungszahl umgerechnet.
    bezug = str(g.get("umrichterBezug") or "einwindung").strip().lower()
    if bezug == "wicklung":
        n_wdg = max(1, int(ema_wicklung.windungen(g)))
        quelle = "wicklung"
    else:
        n_wdg = WINDUNGEN_JE_NUT
        quelle = "bezugswicklung"

    return {"v_dc_V": v_dc, "i_max_A": i_max, "n_wdg": int(n_wdg),
            "n_quelle": quelle, "n_module": _k,
            # Was am EINZELNEN Modul steht -- die Zahl, die jemand einkauft.
            "v_modul_V": v_dc / float(_k),
            "v_dc_1t": v_dc / float(n_wdg),
            "i_max_1t": i_max * float(n_wdg)}


def umrichter_passt(geom: dict, rpm_max: float) -> dict:
    """Passt die Wicklung zum eingestellten Umrichter? -- gerechnet, nicht geraten.

    Der Entwurfsschritt, den sonst niemand macht: bei ``rpm_max`` muss die
    Gegen-EMK unter die Spannungsgrenze passen, aber nicht beliebig weit darunter
    liegen -- sonst wird der Umrichter nie ausgenutzt und die Maschine braucht fuer
    dasselbe Moment unnoetig viel Strom. Zurueck kommt die Windungszahl, die passen
    wuerde (``n_soll``), statt sie stillschweigend selbst zu setzen: welche Wicklung
    gebaut wird, entscheidet nicht das Rechenwerkzeug.
    """
    u = umrichter(geom, rpm_max)
    # Die Falle, die genau hier auffallen muss: eine Klemmenspannung vorgeben und
    # den Bezug stehen lassen. Dann gelten die 24 V fuer eine Wicklung mit EINER
    # Windung je Nut -- rechnerisch widerspruchsfrei, gemeint war es nie.
    v_gesetzt = float((geom or {}).get("inverterVdc") or 0.0)
    i_gesetzt = float((geom or {}).get("inverterImax") or 0.0)
    if u["n_quelle"] != "wicklung" and (
            (v_gesetzt and abs(v_gesetzt - INVERTER_V_DC) > 1e-9)
            or (i_gesetzt and abs(i_gesetzt - INVERTER_I_MAX) > 1e-9)):
        return {"ok": False, "bezug_fehlt": True,
                "text": (f"Umrichtergrenzen sind gesetzt ({u['v_dc_V']:.0f} V / "
                         f"{u['i_max_A']:.0f} A), gelten aber weiter fuer EINE Windung "
                         f"je Nut. Als Klemmenwerte: --set umrichterBezug=wicklung"),
                **u}
    try:
        emf_1t = float(compute_performance(
            geom, _analytical_Bgap(geom), float(rpm_max))["emf_peak_V"])
    except Exception as e:                              # noqa: BLE001
        return {"ok": True, "unbestimmt": str(e), **u}
    if emf_1t <= 1e-9 or not rpm_max:
        return {"ok": True, "unbestimmt": "keine Gegen-EMK bestimmbar", **u}
    v_ph = u["v_dc_V"] / math.sqrt(3.0)
    n_soll = max(1, int(math.floor(SPANNUNGSRESERVE * v_ph / emf_1t)))
    ausnutzung = emf_1t * u["n_wdg"] / v_ph
    return {"ok": bool(0.4 <= ausnutzung <= SPANNUNGSRESERVE),
            "n_soll": n_soll, "spannungsausnutzung": round(ausnutzung, 3),
            "emf_1t_V": round(emf_1t, 4), "reserve": SPANNUNGSRESERVE, **u}


def r_gap_m(geom: dict) -> float:
    """Mittlerer Luftspaltradius [m], fuer beide Bauformen."""
    import ema_radien
    return ema_radien.radien(geom)["r_gap_mm"] / 1000.0


def zielfeld_luftspalt(geom: dict, axial_mm: float | None = None) -> tuple:
    """Auf WELCHES Luftspaltfeld eicht der FDM -- je Maschinenart.

    **Der FDM loeste seit dem 20.09.2026 die richtige Geometrie und meldete
    trotzdem fuer alle fuenf Bauarten dieselbe Zahl.** Gemessen am frischen
    Payload, fuenf verschiedene Laeufer im Raster::

        pmsm   B_gap 0,6300 T   Kt 0,0410
        asm    B_gap 0,6300 T   Kt 0,0410
        synrm  B_gap 0,6300 T   Kt 0,0410
        eesm   B_gap 0,6300 T   Kt 0,0410
        gsm    B_gap 0,6300 T   Kt 0,0410

    Der Grund steht in ``_analytical_Bgap``: sie rechnet aus ``Br_NdFeB`` und
    ``magThick`` und kennt keine Maschinenart. Das Raster war seit dem Umbau
    richtig, der ANKER nicht -- und weil der FDM seine Amplitude auf ihn eicht
    (``sf = B_analytical / pk_fdm``), kam am Ende fuer jede Bauart die PSM
    heraus. Gemeldet als „es ist wieder eine PSM ohne Magnete".

    Jede Art bringt ihre eigene Antwort mit, und sie war jedesmal schon da:

    ============ ====================== ==============================
    Art          Quelle                 was sie bedeutet
    ============ ====================== ==============================
    ``pmsm``     ``_analytical_Bgap``   der Magnet, unveraendert
    ``asm``      ``ema_asm.ziel_feld``  Ziel-Luftspaltfeld der
                                        Magnetisierung (``bZielT``)
    ``eesm``     ``ema_eesm.ziel_feld`` dasselbe, ueber die Erregung
    ``gsm``      ``ema_gsm.ziel_feld``  Feld unter dem Polschuh
    ``synrm``    ``ema_synrm``          **keine eigene Erregung** -- ihr
                                        Luftspaltfeld kommt allein vom
                                        Staenderstrom
    ============ ====================== ==============================

    Die Reluktanzmaschine ist der interessante Fall und der Grund, warum hier
    ein Paar herauskommt statt einer Zahl: ihr Feld im **Leerlauf ist null**,
    und das ist kein Mangel, sondern ihre Bauart. Wer dort 0,63 T hinschreibt,
    behauptet einen Magneten. Das zweite Element sagt deshalb, WOHER die Zahl
    kommt -- ``"magnet"``, ``"erregung"`` oder ``"staender"`` --, damit der
    Aufrufer eine Null nicht fuer einen Rechenfehler haelt.

    Gibt ``(b_gap_T, quelle)``.
    """
    try:
        import ema_maschinenart
        art = ema_maschinenart.art_code(geom)
    except Exception:                                        # noqa: BLE001
        art = "pmsm"

    if art == "pmsm":
        return _analytical_Bgap(geom), "magnet"
    if art == "synrm":
        # Kein eigener Erreger: was im Luftspalt steht, hat der Staender
        # hineingetragen. Im Leerlauf ist das null.
        return 0.0, "staender"
    for modul, name in (("ema_asm", "asm"), ("ema_eesm", "eesm"),
                        ("ema_gsm", "gsm")):
        if art == name:
            try:
                return float(__import__(modul).ziel_feld(geom)), "erregung"
            except Exception:                                # noqa: BLE001
                break
    return _analytical_Bgap(geom), "magnet"


def _analytical_Bgap(geom: dict) -> float:
    """Open-circuit air-gap flux density [T] from a magnetic-circuit estimate.

    IPM/V-magnets concentrate flux: the magnet source width per pole is the sum
    of the leg widths (2 for a V), referenced to the pole-arc width. The previous
    single-leg ``cos(magAngle/2)`` projection under-counted this badly and gave
    unrealistically low B_gap (~0.2 T for a 280 mm motor). ``eta_mag`` is a rough
    V-opening efficiency so the magAngle slider still moves the result.
    """
    hm = float(geom["magThick"])                          # thickness in flux path [mm]
    g  = luftspalt_mm(geom)
    kc = 1.15                                              # Carter coefficient

    poles      = int(geom["p"]) * 2
    # **Axial wird DELEGIERT, nicht abgewiesen** (07.10.2026). Hier stand
    # `_axial_tor(...)` hinter dem `statorID`-Zugriff, und beides war an dieser
    # Stelle falsch: der Lauf BRAUCHT ein Luftspaltfeld, und fuer die Scheibe
    # gibt es das richtige -- die Arbeitsgerade `Br*hm/(hm+mu_r*kc*g)*alpha` aus
    # `ema_axial_fdm.eichung_magnet`, dieselbe Groesse, auf die auch die
    # Zeichenseite und der Mehrschnitt eichen. Abzuweisen hiess, jeden
    # Axiallauf zu toeten, nachdem Feld, Betriebspunkt und Eckdrehzahl schon
    # gerechnet waren; eine radiale Zahl zurueckzugeben waere der Fehler, gegen
    # den das Tor gebaut war. Delegieren ist beides nicht.
    #
    # Die Abzweigung steht VOR `geom["statorID"]`: eine Scheibe hat keine
    # Statorbohrung, und der Payload traegt dort nur, was die radiale Maske
    # zufaellig noch enthaelt. Der Import ist funktionslokal, weil
    # `ema_axial_fdm` dieses Modul selbst importiert (Ringschluss).
    import ema_fluss as _flx
    if _flx.flussweg(geom) == "axial":
        import ema_axial_fdm as _axf
        return float(_axf.eichung_magnet(geom))

    pole_pitch = math.pi * geom["statorID"] / poles        # [mm]
    _legs, meta = magnet_legs(geom)
    f_orient   = _orient_factor(geom)                       # 90°-rotation flux scaling
    if meta.is_surface:
        # Surface magnets occupy the outer rotor band (inside the OD) and face the
        # air gap directly; gap = statorID/2 - rotorOD/2 (normal mechanical gap).
        g_s   = luftspalt_mm(geom)
        perm  = hm / (hm + MU_R_MAG * kc * g_s)
        alpha_i = min(meta.eta_hint, 0.98)                  # pole-arc coverage
        B_gap = Br_NdFeB * perm * alpha_i * f_orient
        return float(np.clip(B_gap, 0.05, 1.5))

    if meta.flux_focusing:
        # Spoke: tangential magnets concentrate flux into the iron pole. The
        # concentration factor = magnet radial face length / pole-arc width, so
        # B_gap can exceed Br when the pole pitch is small (high pole count).
        # Die konzentrierende Flaeche ist die radiale Laenge DES MAGNETEN, nicht
        # der Ringraum zwischen Welle und Rotorrand. Hier stand
        # ``r_rot - r_shaft - 2*1.0`` — also der ganze Ringraum abzueglich eines
        # hartkodierten 1-mm-Stegs, der weder ``BRIDGE_MM`` noch die runde
        # Taschenkappe kennt. An der Beispielmaschine (75/60, 10 Pole) sind das
        # 19,3 mm gegen 12,5 mm wirklich vorhandenen Magneten: das Feld wurde um
        # die Haelfte zu gross gerechnet, und zwar unabhaengig davon, wie lang
        # der Magnet gezeichnet ist.
        #
        # Jetzt aus ``magnet_legs`` — derselben Quelle, aus der die Zeichnung und
        # der Rasterer bauen. Damit folgt das Feld dem Magneten, und die OFFENE
        # Tasche (``ema_topology.taschenoeffnung``) wirkt hier, wo sie hingehoert:
        # ohne Aussensteg reicht der Magnet bis an den Luftspalt und konzentriert
        # ueber seine ganze Laenge.
        h_rad = max((_legs[0].length if _legs else 0.0), 1.0)
        k_fc  = h_rad / pole_pitch
        perm  = hm / (hm + MU_R_MAG * kc * g)
        B_gap = Br_NdFeB * perm * k_fc * f_orient
        return float(np.clip(B_gap, 0.05, 2.2))

    n_legs     = meta.n_legs_per_pole                       # topology leg count
    eta_mag    = meta.eta_hint                              # opening efficiency
    # Streuung. Die 0,85 waren EINE Zahl fuer ZWEI Wege: den Steg zwischen Tasche
    # und Rotorrand (kurzschliesst den Magneten) und die Stirnstreuung (kann man
    # nicht abstellen). Solange der Steg immer stand, war das gleichgueltig --
    # seit er sich weglassen laesst (``ema_topology.taschenoeffnung``), ist es das
    # nicht mehr: eine offene Tasche nimmt genau den ersten Weg heraus.
    #
    # Aufgeteilt, NICHT neu bemessen: das Produkt der beiden Faktoren ist bei
    # geschlossener Tasche exakt die alte 0,85, bestehende Rechnungen aendern sich
    # also um keine Stelle. Wo die Trennlinie liegt (0,92 Stirnstreuung), ist eine
    # ANNAHME und keine Messung -- die belastbare Aussage zur offenen Tasche kommt
    # aus dem Feldlauf (cae_cli.py feld2d), nicht aus dieser Formel.
    import ema_topology as _topo
    _steg_a, _steg_i = _topo.stegbreite_mm(geom)
    k_leak = K_LEAK_STIRN * (1.0 if _steg_a <= 0.0 else K_LEAK_STEG)
    # Flux concentration / pole coverage: magnet source width vs pole arc.
    #
    # GEZEICHNETE Geometrien rechnen je Leg. Grund, gemessen am 08.09.2026 an
    # einer 280er-Maschine mit ``magShape:"custom"``: mit ``n_legs*magWidth`` und
    # ``perm(magThick)`` liest die Formel die PARAMETRISCHEN Felder, die bei einer
    # gezeichneten Geometrie nichts ueber die Zeichnung aussagen. Zwei Magnete zu
    # 6 mm und zwei zu 60 mm Laenge ergaben beide 0,4134 T, 2 mm und 6 mm Dicke
    # ebenso, 0 Grad und 35 Grad Neigung ebenso -- allein die ANZAHL bewegte etwas,
    # und die genau linear (2 -> 0,4134, 4 -> 0,8268).
    #
    # Das ist der Anker, an dem das FDM-Feld kalibriert wird, und er traegt Kt,
    # den Strom und ueber ihn die Verluste. Der Magnetfeinschliff
    # (``ema_design_optimize``) verschiebt Magnetkoordinaten und bewertet damit --
    # seine Zielgroesse aenderte sich also nie; dasselbe traf die Vorsortierung der
    # KI-Entwuerfe und das Auto-Label im Trainingssatz. Siehe BEFUNDE.md.
    #
    # Fuer lauter GLEICHE Legs ist die Summe unten exakt die alte Formel -- das
    # ist die Probe, dass hier nichts neu bemessen, sondern nur richtig zugeordnet
    # wurde. Die parametrischen Bauformen aendern sich um keine Stelle.
    #
    # Grenze, die dazugehoert: die Formel wird damit EMPFINDLICH fuer die
    # Zeichnung, nicht automatisch RICHTIG fuer jede denkbare Anordnung.
    # ``len_i/pole_pitch`` unterstellt, dass der Magnet zum Spalt hin wirkt; ein
    # tangential tief im Laeufer liegender traegt anders bei. Die belastbare
    # Aussage kommt aus ``feld2d``, nicht von hier.
    if meta.code == "custom" and _legs:
        alpha_i = 0.0
        for lg in _legs:
            h_i = max(float(lg.thickness), 0.01)
            perm_i = h_i / (h_i + MU_R_MAG * kc * g)
            # Die NEIGUNG gehoert dazu, und sie ist keine Zutat: bei einem
            # quermagnetisierten Magneten (``perp``, der Normalfall) zeigt die
            # Magnetisierung senkrecht zur Langachse, ihre radiale Projektion ist
            # also |sin(tilt)| -- genau das, was die parametrischen Bauformen als
            # ``eta_hint = sin(magAngle/2)`` mitfuehren. Ohne diesen Faktor lag
            # dieselbe V-Geometrie gezeichnet 15,5 % ueber der parametrischen,
            # und ein waagerecht liegender Magnet zaehlte so viel wie ein
            # steiler. Dieselbe Projektion rechnet ``_orient_factor``.
            if lg.mag_mode == "perp":
                eta_i = abs(math.sin(lg.tilt))
            else:                                   # radial magnetisiert
                eta_i = 1.0
            alpha_i += perm_i * float(lg.length) / pole_pitch * eta_i
        alpha_i = min(alpha_i * k_leak, 0.92)
        B_gap = Br_NdFeB * alpha_i * f_orient
        return float(np.clip(B_gap, 0.05, 1.5))

    alpha_i    = min(n_legs * float(geom["magWidth"]) / pole_pitch * k_leak * eta_mag, 0.92)

    perm  = hm / (hm + MU_R_MAG * kc * g)                   # magnet load-line permeance
    B_gap = Br_NdFeB * perm * alpha_i * f_orient
    return float(np.clip(B_gap, 0.05, 1.5))


def _analytical_Barm(geom: dict, i_pk: float) -> float:
    """Peak fundamental armature-reaction air-gap flux density [T] at peak
    stator current ``i_pk`` [A].

    Standard distributed-winding estimate: the three phases set up a rotating
    MMF wave of peak amplitude F = (3/2)·(4/π)·(N_ph·k_w/(2p))·i_pk per pole,
    driven across the Carter-corrected q-axis air gap.  1 turn/slot is assumed,
    matching ``estimate_dq_currents`` (N_ph = slots/3, k_w = 0.95).  This is the
    calibration target for the FDM *stator* field, exactly as ``_analytical_Bgap``
    is for the *magnet* field — the two equivalent-current systems (dipolar
    curl-of-M vs. net slot current) have very different field-transfer gains and
    must be scaled independently.
    """
    if i_pk <= 1e-6:
        return 0.0
    p       = max(int(geom["p"]), 1)
    n_slots = int(geom["slots"])
    g       = luftspalt_mm(geom)                                     # air gap [mm]
    kc      = 1.15                                                     # Carter factor
    k_w     = 0.95                                                     # winding factor
    N_ph    = max(n_slots / 3.0, 1.0)                                 # turns/phase (1/slot)
    g_eff_m = max((kc * g) / 1000.0, 1e-6)                            # q-axis path [m]
    F_pk    = 1.5 * (4.0 / math.pi) * (N_ph * k_w / (2.0 * p)) * i_pk
    B_arm   = MU0 * F_pk / g_eff_m
    return float(np.clip(B_arm, 0.0, 5.0))


def stapellaenge_m(geom: dict, axial_mm=None) -> float:
    """Blechpaketlaenge in **Metern** — die EINE Stelle, an der sie bestimmt wird.

    Reihenfolge: ausdrueckliche Angabe → ``geom["axialLen"]`` → 80 mm.

    **Warum der mittlere Schritt noetig war** (Befund 12.09.2026, s. ``BEFUNDE.md``):
    ``axial_mm`` war ein OPTIONALES Argument mit einem stillen Rueckfall auf feste
    80 mm, und vier Produktivstellen gaben es nicht mit — der schnelle Bewerter
    (``ema_optimize._eval_geom``, an dem Zielwertoptimierung, Parameterstudie,
    Magnet-Feinoptimierer und die Vorsortierung der KI-Entwuerfe haengen), die
    Feldbilder der Parameterstudie, die statische EM-Stufe der Pipeline samt
    Drehzahl-Sweep und der Handy-Pfad. ``psi_pm`` und damit ``Kt`` sind in L
    **linear**; gemessen stand ``Kt`` ueber 40…120 mm auf 0,0410 Nm/A still, wo
    0,021/0,041/0,062 richtig sind — bei 40 mm also um den Faktor 2 zu hoch.

    Der Rueckfall gehoert deshalb nicht auf eine Zahl, sondern auf die
    Geometrie: jeder Aufrufer, der die Laenge ohnehin in seinem ``geom`` fuehrt,
    ist damit richtig, auch der naechste, der das Argument vergisst. Eine
    ausdrueckliche Angabe gewinnt weiterhin — dort, wo die Laenge NEBEN der
    Geometrie gefuehrt wird (``payload["axial_len"]``, der Studien-Sweep), ist
    sie die massgebliche.

    Die 80 mm bleiben als letzter Rueckfall, damit eine Geometrie ohne
    ``axialLen`` (Handzeichnungen, aeltere Testsaetze) weiter rechnet.
    """
    try:
        if axial_mm is not None and float(axial_mm) > 0.0:
            return float(axial_mm) / 1000.0
    except (TypeError, ValueError):
        pass
    try:
        L = float((geom or {}).get("axialLen") or 0.0)
        if L > 0.0:
            return L / 1000.0
    except (TypeError, ValueError):
        pass
    return 0.080


def compute_performance(geom: dict, B_gap: float, rpm: float = 1000.0,
                        axial_mm: float | None = None) -> dict:
    """Key EM performance metrics from air gap flux density.

    axial_mm: stack length [mm]; without it ``geom["axialLen"]``, sonst 80 mm
    (s. ``stapellaenge_m``). Kt, psi_pm und EMK sind darin linear.
    """
    p       = int(geom["p"])
    poles   = p * 2
    n_slots = int(geom["slots"])
    L_ax    = stapellaenge_m(geom, axial_mm)
    # Die FLUSSFLAECHE kommt aus ``ema_fluss`` -- EINE Quelle fuer beide
    # Flusswege. Radial ist ``a_fluss_m2`` ziffernweise ``r_gap_m(geom) * L_ax``,
    # also genau der Ausdruck, der hier stand; axial ist es das r^1-gewichtete
    # Integral ueber den Ringraum, ``n*(Ro^2-Ri^2)/2``.
    #
    # Warum nicht weiter ``R_gap * L_ax``: bei einer Scheibe gibt es keinen
    # Spaltradius, und die Flaeche faellt nicht in ein Produkt aus Radius und
    # Laenge auseinander. Ein Ersatzradius traefe hier oder beim Moment daneben,
    # nie beides -- gemessen 1,49 gegen 1,66 (s. ema_fluss-Modulkopf).
    import ema_fluss
    _fl     = ema_fluss.flaechen(geom, axial_mm)
    A_fluss = _fl["a_fluss_m2"]                                      # m^2
    R_gap   = _fl.get("r_fluss_m", 0.0)                              # m, nur radial

    # Flux linkage (normalised, 1 turn per slot assumed)
    #
    # **Der ``(2/pi)``-Term setzt eine GRUNDWELLENAMPLITUDE voraus.** Er ist der
    # Mittelwert einer halben Sinuswelle ueber ihre Amplitude; eingesetzt in
    # ``Phi = (2/pi)*B*tau_p*L`` ist das der Grundwellenfluss je Pol, und nur so
    # geht die Hausbruecke ``ema_asm.k_norm = pi*k_w*N_ph/p^2`` auf (nachgemessen
    # am 16.10.2026: ``psi_haus*k_norm / psi_phys`` = **1,0000** mit der
    # Grundwelle, 0,6866 mit dem Flussmittelwert).
    #
    # Axial kam hier bis zum 16.10.2026 der **Flussmittelwert** herein:
    # ``_analytical_Bgap`` delegiert fuer die Scheibe an
    # ``ema_axial_fdm.eichung_magnet``, und das ist ausdruecklich
    # ``Spitze * alpha``. ``formfaktor_grundwelle`` bringt ihn auf die
    # Grundwelle -- MULTIPLIKATIV, damit der Faktor auch auf ein gemessenes
    # ``B_gap`` wirkt, statt es durch einen analytischen Wert zu ersetzen.
    # Siehe ``BEFUNDE.md``, 16.10.2026.
    #
    # **Radial bleibt Ziffer fuer Ziffer unberuehrt** (``B_1 = B_gap``). Dort
    # ist die Lage eine andere und ungeklaert: ``run_em_analysis`` pinnt die
    # SPITZE des geloesten Feldes auf ``_analytical_Bgap``, und die geloeste
    # Grundwelle landet damit nahe daran (gemessen SPM 0,956x, V-Form 0,570x).
    # Das hier mitzuaendern wuerde jedes abgelegte Projekt verschieben und ist
    # eine Entscheidung und keine Reparatur; der Befund steht in ``BEFUNDE.md``.
    B_1 = B_gap
    if _fl["flussweg"] == "axial":
        import ema_axial_fdm as _axf
        B_1 = B_gap * _axf.formfaktor_grundwelle(geom)
    psi_pm  = p * (2 / math.pi) * B_1 * A_fluss
    omega_e = rpm * 2 * math.pi / 60 * p
    emf_pk  = psi_pm * omega_e
    emf_rms = emf_pk / math.sqrt(2)
    Kt      = 1.5 * p * psi_pm  # Nm / A_pk

    from math import gcd
    lcm = poles * n_slots // gcd(poles, n_slots)
    # Rastmoment aus ``ema_rastmoment`` statt aus der frueheren Zeile
    #     T = Br_NdFeB * R_gap * L_ax * 0.05 / lcm * 1000
    # die die Remanenz des WERKSTOFFS statt des Luftspaltfelds nahm, einen Beiwert
    # 0,05 ohne Herkunft trug und -- der eigentliche Mangel -- die NUTOEFFNUNG gar
    # nicht kannte. Sie ist der staerkste Hebel ueberhaupt: zwei Auslegungen mit
    # gleicher Pol- und Nutzahl bekamen dieselbe Zahl, egal wie weit die Nut zum
    # Luftspalt hin aufging. Faellt der Aufruf aus (unvollstaendige Geometrie), gilt
    # weiter die alte Zeile, damit ``compute_performance`` nie an ihr scheitert.
    try:
        # ``ema_rastmoment`` rechnet die NUTOEFFNUNG einer zylindrischen Bohrung.
        # Bei einer Scheibe waere das ein radiales Nutungsmodell unter fremdem
        # Namen -- genau die stille Ersatzrechnung, gegen die ``ema_fluss``
        # gebaut ist. Axial faellt es deshalb ausdruecklich auf den Rueckfall.
        if _fl["flussweg"] != "radial":
            raise NotImplementedError("Nutungsmodell ist auf die Bohrung gebaut")
        import ema_rastmoment
        T_cogging_est = ema_rastmoment.rastmoment(geom, B_gap, L_ax * 1000.0)["T_rast_Nm"]
    except Exception:                                                # noqa: BLE001
        # Der Rueckfall nimmt dieselbe Flussflaeche und ist damit fuer beide
        # Flusswege gebildet; radial ist er ziffernweise die alte Zeile.
        T_cogging_est = Br_NdFeB * A_fluss * 0.05 / lcm * 1000       # Rueckfall

    return {
        "B_gap_T":          round(B_gap, 3),
        # Die Grundwellenamplitude, aus der psi wirklich gebildet wurde. Radial
        # ist sie B_gap; axial steht hier, was der Formfaktor daraus gemacht hat
        # -- sonst liest sich psi wie aus B_gap gerechnet, und es ist es nicht.
        "B1_T":             round(B_1, 3),
        "psi_pm_Wb":        round(psi_pm, 4),
        "emf_peak_V":       round(emf_pk, 1),
        "emf_rms_V":        round(emf_rms, 1),
        "Kt_Nm_per_A":      round(Kt, 3),
        "T_cogging_Nm":     round(abs(T_cogging_est), 3),
        "air_gap_mm":       round(luftspalt_mm(geom), 2),
        "pole_pairs":       p,
        "n_slots":          n_slots,
        "rpm":              rpm,
        "lcm_slots_poles":  lcm,
    }


# ── Saliency estimate ─────────────────────────────────────────────────────────

# Plausible span of the pure gap-ratio saliency term, used to place a rotor
# inside its researched band.  1.6 = thin magnet against a wide gap
# (h_m/g ≈ 2), 4.5 = thick magnet against a tight gap (h_m/g ≈ 12).
XI_GEO_SPAN = (1.6, 4.5)

# Torque margin ``estimate_dq_currents`` adds on top of the requested load, so the
# operating point is not sitting exactly on the limit.  Named because consumers that
# want the *exact* torque the returned currents produce (e.g. the reluctance share in
# ``ema_paarvergleich``) need the same number — guessing it there would be a silent
# drift the moment this value changes.
DQ_TORQUE_MARGIN_NM = 5.0


def _axial_tor(geom: dict, was: str) -> None:
    """Diese Formel steht auf einem RADIALEN Laeufer -- axial gibt es ihn nicht.

    Gemessen am 05.10.2026 (s. ``BEFUNDE.md``): ein Payload mit
    ``fluxPath="axial"`` traegt weiterhin ``magShape="v"`` aus der Schemavorgabe,
    und ``magnet_legs`` liefert dafuer **zwei V-Schenkel je Pol mit tilt +-60
    Grad**. ``estimate_saliency`` kam damit auf **2,589** -- die Salienz einer
    V-Tasche, die es auf einer Scheibe nicht gibt -- und ueber
    ``estimate_dq_currents`` ging daraus ein ``i_d = -9,9 A`` in den
    Betriebspunkt der Feldstufe. Der Lauf trug also innen einen IPM-Laeufer.
    """
    import ema_fluss
    if ema_fluss.flussweg(geom) == "axial":
        raise ema_fluss.FlusswegNichtUnterstuetzt(
            f"Axialfluss: {was} steht auf der LAEUFERTOPOLOGIE eines "
            f"Radiallaeufers (magnet_legs/magShape). Der Payload traegt dort "
            f"weiterhin die Schemavorgabe 'v', und daraus faellt die Salienz "
            f"einer V-Tasche, die eine Scheibe nicht hat. Die axiale Maschine "
            f"hat Oberflaechenmagnete auf der Scheibe; ihren Betriebspunkt "
            f"rechnet ema_axial_fdm.betriebspunkt.")


def estimate_saliency(geom: dict) -> float:
    """Estimate Lq/Ld saliency ratio from magnetic circuit reluctance.

    d-axis path: air gap (Carter-corrected) + magnet thickness / µ_r  → high reluctance → low Ld.
    q-axis path: air gap only                                           → low  reluctance → high Lq.

    Slot leakage and fringing reduce apparent saliency vs the pure gap ratio;
    k_leak = 0.35 is an empirical correction consistent with published IPM data.

    ⚠ The gap-ratio term alone is **topology-blind**: it reads only ``g`` and
    ``magThick``, so V, U, Delta, Doppel-V, Speiche and the flat bar all came out
    with the *same* ξ at equal magnet thickness — which is precisely the
    distinction that matters when those arrangements are compared against each
    other (``ema_paarvergleich``).

    The fix keeps both halves honest and separable:

    * the **researched band** ``ema_referenz.SALIENZ_BAND[code]`` says how far a
      given arrangement can be pushed at all (literature, with sources, marked
      as foreign text — never mixed with computed values);
    * the **geometry** decides where inside that band this particular rotor
      lands, via the same gap-ratio term as before, normalised over its own
      plausible span ``XI_GEO_SPAN`` (thin magnet / wide gap → bottom of the
      band, thick magnet / tight gap → top).

    Two independent checks that this is not just a rescaling: the measured
    48-slot/8-pole pair from the same thesis gives Speiche 0.689/0.264 = 2.61 and
    Doppel-V 1.002/0.304 = 3.30, and a rotor of that shape lands here at ≈2.5 and
    ≈3.2.  Topologies without a researched band (``custom``) keep the previous
    behaviour unchanged.
    """
    # **Axial wird NICHT abgewiesen, sondern geantwortet** (07.10.2026).
    # Bis dahin stand hier `_axial_tor(...)`, und das war an dieser Stelle die
    # falsche Haertegrad: es brach jeden Axiallauf aus der Oberflaeche ab,
    # nachdem Feld und Betriebspunkt schon gerechnet waren. Der Grund des Tors
    # bleibt richtig -- `magnet_legs` liefert fuer einen axialen Payload die
    # V-Schenkel der Schemavorgabe und daraus faellt die Salienz einer Tasche,
    # die eine Scheibe nicht hat (gemessen 2,589, und ueber
    # `estimate_dq_currents` ging daraus ein i_d in den Betriebspunkt).
    #
    # Nur ist "1,0" hier die RICHTIGE Antwort und nicht bloss die harmlose: die
    # Scheibe traegt Oberflaechenmagnete, Ld = Lq, kein Reluktanzmoment. Genau
    # das setzt `ema_axial_fdm.betriebspunkt` ohnehin voraus und sagt es in
    # seiner `grenzen`-Liste ("ein vergrabener Scheibenmagnet oder ein
    # Reluktanzlaeufer waere salient und ist NICHT gerechnet") -- die Auskunft
    # steht also da, wo sie hingehoert, und muss nicht als Abbruch kommen.
    # `_analytical_Bgap` weist weiter ab, und das ist dort richtig: eine
    # radiale Luftspaltzahl unter axialem Namen war der Anlass des Tors.
    import ema_fluss as _flx
    if _flx.flussweg(geom) == "axial":
        return 1.0
    import ema_referenz

    _legs, meta = magnet_legs(geom)
    band = ema_referenz.salienz_band(meta.code)

    if meta.is_surface:
        # SPM/Halbach: Ld ≈ Lq, negligible saliency — geometry has nothing to say.
        return float(np.clip(1.02, *band) if band else 1.02)

    g   = luftspalt_mm(geom)                                     # air gap [mm]
    hm  = float(geom.get("magThick", 8.0))                       # magnet thickness [mm]
    kc  = 1.15                                                    # Carter factor
    g_d = g * kc + hm / MU_R_MAG     # effective d-axis reluctance path [mm]
    g_q = g * kc                      # effective q-axis reluctance path [mm]
    xi  = 1.0 + 0.35 * (g_d / g_q - 1.0)

    if band:
        lo_g, hi_g = XI_GEO_SPAN
        t = float(np.clip((xi - lo_g) / (hi_g - lo_g), 0.0, 1.0))
        return float(band[0] + t * (band[1] - band[0]))

    if meta.salient_xi_hint > 0:      # reluctance-dominated topologies (PMa-SynRM)
        xi = max(xi, meta.salient_xi_hint)
    if meta.flux_focusing:
        return float(np.clip(meta.salient_xi_hint or 1.6, 1.2, 2.5))
    hi = 7.0 if meta.reluctance_dominated else 5.0
    return float(np.clip(xi, 1.5, hi))


def eckdrehzahl(geom: dict, b_gap_t: float, v_dc: float | None = None) -> float:
    """Die Eckdrehzahl [min-1] -- EINE Quelle fuer alle, die sie brauchen.

    Oberhalb davon reicht die Umrichterspannung nicht mehr fuer die Gegen-EMK,
    und es muss feldgeschwaecht werden. Gerechnet wird ueber die EMK bei
    1000 min-1: ``rpm_base = 1000 * 0.4 * (v_dc/sqrt(3)) / emf_1``. Der Faktor
    0,4 ist die Spannungsreserve, mit der ``estimate_dq_currents`` seit jeher
    rechnet -- er steht hier, damit er nur an EINER Stelle steht.

    Diese Funktion gibt es, weil die Zahl vorher an vier Stellen anders
    entstand: ``estimate_dq_currents`` rechnete sie inline, ``server`` hatte
    eine Abschrift (``_rpm_base_von``), und ``ema_pipeline`` ERBTE sie aus der
    ersten Zeile der Bilder-Drehzahlliste -- siehe ``BEFUNDE.md``,
    15.09.2026. Die letzte Fassung verstellte auf einem WLTP-Lauf den
    Eisenverlust um Faktor 0,20 und machte 98,9 % des ausgewiesenen
    Kupferverlusts zu einem Feldschwaechstrom, den es nicht gibt.
    """
    try:
        if v_dc is None:
            v_dc = float(umrichter(geom, 0.0)["v_dc_1t"])
        emf_1 = float(compute_performance(geom, float(b_gap_t), 1000.0)["emf_peak_V"])
        if emf_1 <= 0:
            return ECKDREHZAHL_ERSATZ
        return 1000.0 * 0.4 * (float(v_dc) / math.sqrt(3.0)) / emf_1
    except Exception:                                            # noqa: BLE001
        return ECKDREHZAHL_ERSATZ


# ── main entry point ──────────────────────────────────────────────────────────

def estimate_dq_currents(geom: dict, rpm: float, load_nm: float,
                          v_dc: float | None = None, b_gap_t: float = 1.0,
                          rpm_base: float | None = None) -> tuple[float, float]:
    """Physics-based i_q (load) + i_d (field-weakening) for a given RPM/load.

    Below base speed the operating point follows **MTPA** (max torque per amp): a
    salient IPM (ξ = Lq/Ld > 1) injects a negative d-axis current to add reluctance
    torque T_rel = 1.5·p·(Ld−Lq)·i_d·i_q on top of the magnet torque, so for a given
    torque it uses less current than pure i_q (i_d=0). Non-salient rotors (SPM,
    ξ≈1) keep i_d=0. Above base speed, field-weakening adds a further demagnetising
    d-current on top of the MTPA point (geometry-derived ξ; continuous at rpm_base).
    """
    # Die Grenzen kommen aus ``geom`` (``umrichter``), nicht mehr aus Modulglobalen.
    # Gerechnet wird durchweg auf EINE Windung je Nut -- dieselbe Bezugsgroesse wie
    # Kt und psi_pm --, also mit den auf sie umgerechneten Grenzen. Ein ausdruecklich
    # uebergebenes ``v_dc`` gilt als schon umgerechnet und sticht (alte Aufrufer).
    _u     = umrichter(geom, rpm)
    i_lim  = _u["i_max_1t"]
    v_dc   = _u["v_dc_1t"] if v_dc is None else float(v_dc)
    perf   = compute_performance(geom, b_gap_t, rpm)
    Kt     = max(perf["Kt_Nm_per_A"], 1e-3)
    psi_pm = max(float(perf.get("psi_pm_Wb", 0.0)), 1e-6)
    p      = int(geom["p"])
    T_req  = float(load_nm) + DQ_TORQUE_MARGIN_NM
    # Die Untergrenze von 5 A war fuer eine 800-A-Maschine gedacht und waere bei
    # einem kleinen Antrieb schon die halbe Stromgrenze. Sie bleibt, skaliert aber
    # mit: nie mehr als ein Hundertstel dessen, was der Umrichter kann.
    i_min  = min(5.0, 0.01 * i_lim)
    iq_pure = max(min(T_req / Kt, i_lim), i_min)  # pure-q current for this torque

    if rpm_base is None or rpm_base <= 0:
        rpm_base = eckdrehzahl(geom, b_gap_t, v_dc)

    # ── MTPA operating point (reluctance torque for salient rotors) ──────────────
    xi = estimate_saliency(geom)
    R_gap   = r_gap_m(geom)
    g       = luftspalt_mm(geom) / 1000.0
    hm      = float(geom["magThick"]) / 1000.0
    kc = 1.15; k_w = 0.95; N_ph = max(int(geom["slots"]) / 3.0, 1.0)
    g_eff_d = kc * g + hm / MU_R_MAG
    Ld = (1.5 * (4 / math.pi) * MU0 * (N_ph * k_w) ** 2 *
          (R_gap * 0.080) / (p ** 2 * max(g_eff_d, 1e-6)))     # 80 mm ref (as compute_performance)
    Lq = xi * Ld
    dL = Lq - Ld
    if xi <= 1.05 or dL <= 1e-12:
        iq0, id0 = iq_pure, 0.0                          # non-salient → pure q-axis
    else:
        def _torque(iqv):
            idv = (psi_pm - math.sqrt(psi_pm ** 2 + 8.0 * dL ** 2 * iqv ** 2)) / (4.0 * dL)
            return 1.5 * p * (psi_pm * iqv + (Ld - Lq) * idv * iqv), idv
        lo, hi = 0.0, i_lim                              # T monotonic ↑ in iq → bisection
        for _ in range(40):
            mid = 0.5 * (lo + hi)
            Tm, _ = _torque(mid)
            if Tm < T_req: lo = mid
            else:          hi = mid
        iq0 = 0.5 * (lo + hi)
        _, id0 = _torque(iq0)
        Is = math.hypot(iq0, id0)                        # respect inverter current limit
        if Is > i_lim:
            iq0 *= i_lim / Is; id0 *= i_lim / Is
        iq0 = max(iq0, i_min)

    if rpm <= rpm_base:
        return float(iq0), float(id0)

    # ── field weakening above base: add demagnetising d-current on top of MTPA ──
    fw     = min((rpm - rpm_base) / max(rpm_base, 1.0), 1.5)
    id_fw  = iq_pure * fw / xi                          # ∝ load, ∝ 1/ξ
    id_    = -min(abs(id0) + id_fw, 0.9 * i_lim)        # cap at 90 % of inverter limit
    iq     = max(iq0 * (1.0 - 0.25 * fw), i_min)        # MTPV: slight iq reduction in FW
    return float(iq), float(id_)


def moment_erreichbar(geom: dict, perf: dict, axial_mm: float, rpm: float,
                      load_nm: float, rpm_base: float | None = None,
                      rpm_max: float | None = None,
                      mag: dict | None = None) -> dict:
    """Gibt es diesen Betriebspunkt ueberhaupt? — das Recht auf ein begruendetes Nein.

    ``estimate_dq_currents`` **klemmt** den Strom still auf die Umrichtergrenze
    (``iq_pure = max(min(T_req/Kt, i_lim), i_min)``). Reicht die Grenze fuer das
    geforderte Moment nicht, kommt trotzdem ein Strompaar zurueck, und alles
    dahinter — Verluste, Temperaturen, Wirkungsgrad — wird daraus gerechnet, als
    waere der Punkt erreicht. Ein geklemmter Strom liest sich dann wie ein
    gerechneter Betriebspunkt.

    Gemessen am 12.09.2026 an einer Luftspalt-Parameterstudie: ueber 0,1…2,0 mm
    fiel ``B_gap`` um 28 %, waehrend die Verluste bei ~3900 W nahezu STILLSTANDEN
    und sogar leicht SANKEN — das Bild einer Maschine am Anschlag, bei der das
    Kupfer einen festen Beitrag liefert und nur der kleine Eisenanteil noch B²
    folgt. Zum Vergleich derselbe Sweep an einer Auslegung, die ihren Punkt
    erreicht: 1436 → 3082 W, also +115 %. Daneben standen 375 °C Magnet- und
    404 °C Wicklungstemperatur, als waeren sie gemessen.

    Geurteilt wird ueber ``power_envelope`` — **dieselbe** Kennfeldrechnung, die
    auch die Leistungskurve baut, bei EINER Drehzahl. Damit zaehlt der
    Reluktanzanteil mit: ein Urteil allein aus ``T/Kt`` (reines Magnetmoment)
    waere fuer reluktanzstarke Laeufer falsch — dort traegt die Reluktanz
    gemessen 63–73 % (``ema_referenz``), und die Auslegung wuerde grundlos
    verworfen.

    Rueckgabe: ``erreichbar`` plus die Zahlen, die das Urteil tragen. Wie in
    ``ema_asm`` gilt: was nicht existiert, ist ``None`` und nicht 0,0.
    """
    rpm_max = float(rpm_max or rpm)
    rpm_base = float(rpm_base or rpm)
    T_soll = float(load_nm)
    try:
        adv = compute_advanced_em(geom, perf, axial_mm, rpm_base, rpm_max,
                                  T_soll, mag)
        env = power_envelope(geom, adv, rpm_max=max(1.0, float(rpm)),
                             T_rated_Nm=0.0, n_pts=1)
        T_moeglich = float((env.get("T_peak_Nm") or [0.0])[0])
    except Exception as e:                       # lieber kein Urteil als ein falsches
        return {"erreichbar": None, "grund": f"nicht beurteilbar ({type(e).__name__})",
                "T_moeglich_Nm": None, "T_gefordert_Nm": round(T_soll, 2)}

    u = umrichter(geom, rpm)
    ok = T_moeglich >= T_soll * 0.995            # halbes Prozent Rundungsluft
    aus = {"erreichbar": bool(ok),
           "T_moeglich_Nm": round(T_moeglich, 2),
           "T_gefordert_Nm": round(T_soll, 2),
           "i_max_A": round(u["i_max_A"]),
           "v_dc_V": round(u["v_dc_V"]),
           "grund": ""}
    if not ok:
        aus["grund"] = (
            f"Das geforderte Moment wird bei {rpm:.0f} min-1 nicht erreicht: "
            f"moeglich sind {T_moeglich:.1f} Nm gegen {T_soll:.1f} Nm gefordert "
            f"(Grenzen {u['i_max_A']:.0f} A / {u['v_dc_V']:.0f} V). Der Strom "
            f"steht damit am Anschlag; Verluste und Temperaturen daraus waeren "
            f"keine Aussage ueber einen Betriebspunkt, den es nicht gibt.")
    return aus


def compute_advanced_em(geom: dict, perf: dict, axial_mm: float,
                        rpm_base: float, rpm_max: float, load_nm: float,
                        mag: dict | None = None,
                        magnet_temp_C: float = 20.0) -> dict:
    """Advanced EM metrics: d/q inductances, MTPA, short-circuit current, demag.

    Minimum-viable model on top of the existing linear FDM/analytical estimates:

    • Ld, Lq from a magnetic-circuit magnetising inductance with the same
      "1 turn per slot" normalisation as ``compute_performance`` (so Isc is
      consistent with psi_pm).  Saliency ξ = Lq/Ld is taken from
      ``estimate_saliency`` to stay consistent with field-weakening.
    • MTPA: torque T = 1.5·p·(ψm·iq + (Ld−Lq)·id·iq) maximised over current
      angle β for a set of current magnitudes (motoring-positive convention:
      ξ = Lq/Ld > 1, id < 0 ⇒ positive reluctance torque).
    • Isc = ψm / Ld  (characteristic short-circuit current).
    • Demagnetisation: temperature-corrected Br(T) and the d-axis armature-
      reaction field opposing the magnet; risk flagged near the 0.9·Br knee.

    NOTE: the FDM is linear (constant μ), so Ld/Lq here are unsaturated. A
    saturation-dependent map would require the optional nonlinear μ pass.
    """
    p        = int(geom["p"])
    n_slots  = int(geom["slots"])
    L_ax     = stapellaenge_m(geom, axial_mm)
    R_gap    = r_gap_m(geom)
    g        = luftspalt_mm(geom) / 1000.0                          # m
    hm       = float(geom["magThick"]) / 1000.0
    kc       = 1.15
    k_w      = 0.95
    N_ph     = max(n_slots / 3.0, 1.0)                     # 1 turn/slot → turns/phase

    g_eff_d  = kc * g + hm / MU_R_MAG
    # d-axis magnetising inductance (round-rotor magnetising form)
    Ld = (1.5 * (4 / math.pi) * MU0 * (N_ph * k_w) ** 2 *
          (R_gap * L_ax) / (p ** 2 * max(g_eff_d, 1e-6)))
    xi = estimate_saliency(geom)
    Lq = xi * Ld

    psi_pm = float(perf.get("psi_pm_Wb", 0.0))
    Isc    = psi_pm / Ld if Ld > 1e-9 else 0.0

    # ── MTPA sweep ────────────────────────────────────────────────────────────
    mtpa = []
    betas = np.radians(np.arange(0, 90.5, 1.0))
    for Is in (200.0, 400.0, 600.0, 800.0):
        idv = -Is * np.sin(betas)
        iqv =  Is * np.cos(betas)
        T   = 1.5 * p * (psi_pm * iqv + (Ld - Lq) * idv * iqv)
        k   = int(np.argmax(T))
        mtpa.append({
            "Is_A":     round(Is, 0),
            "beta_deg": round(float(np.degrees(betas[k])), 1),
            "T_Nm":     round(float(T[k]), 1),
            "id_A":     round(float(idv[k]), 0),
            "iq_A":     round(float(iqv[k]), 0),
        })

    # ── Demagnetisation check at worst case (max speed FW + magnet temp) ──────
    Br0   = float(mag.get("Br", Br_NdFeB)) if mag else Br_NdFeB
    a_Br  = float(mag.get("alpha_Br", -0.0012)) if mag else -0.0012
    Br_T  = Br0 * (1.0 + a_Br * (magnet_temp_C - 20.0))
    perm  = hm / (hm + MU_R_MAG * kc * g)
    B_op  = Br_T * perm                                    # magnet load-line B [T]
    _iq, id_fw = estimate_dq_currents(geom, rpm_max, load_nm,
                                      b_gap_t=perf.get("B_gap_T", 1.0),
                                      rpm_base=rpm_base)
    id_pk  = abs(id_fw)
    # d-axis armature-reaction field opposing the magnet (per pole, simplified)
    H_arm  = (N_ph * k_w * id_pk) / (p * max(g_eff_d, 1e-6))
    H_arm_kAm = H_arm / 1000.0
    B_arm  = MU0 * MU_R_MAG * H_arm
    margin = B_op - B_arm

    # Echte Hcj(T)-Prüfung (Saint-Langma-Katalogwerte; Ferrit mit beta_Hcj > 0 -> -40 °C Kältetest!)
    hcj_20 = float(mag.get("Hcj_kAm", 0.0)) if mag else 0.0
    beta_h = float(mag.get("beta_Hcj", 0.0)) if mag else 0.0
    cold_risk = False
    hcj_T_kAm = None
    demag_model = "B_0.9Br_fallback"
    if hcj_20 > 0.0:
        demag_model = "Hcj_T"
        hcj_T_kAm = max(0.0, hcj_20 * (1.0 + beta_h * (magnet_temp_C - 20.0)))
        hot_risk = (margin < 0.1 * Br_T) or (H_arm_kAm >= 0.85 * hcj_T_kAm)
        if beta_h > 0.0:
            # Ferrit verliert Koerzitivfeldstärke bei Kälte (-40 °C)!
            hcj_m40 = max(0.0, hcj_20 * (1.0 + beta_h * (-40.0 - 20.0)))
            cold_risk = H_arm_kAm >= 0.85 * hcj_m40
        demag_risk = hot_risk or cold_risk
    else:
        demag_risk = margin < 0.1 * Br_T

    # Alles hier ist auf EINE Windung je Nut bezogen (s. Kopf). Sobald jemand einen
    # wirklichen Umrichter vorgibt, kommen die KLEMMENwerte daneben -- sonst liest
    # sich ein Kurzschlussstrom von 1452 A wie eine Aussage ueber die gebaute
    # Maschine, waehrend es die einer gedachten Einwindungswicklung ist.
    _u = umrichter(geom, rpm_max)
    _klemme = {}
    if _u["n_wdg"] > 1:
        _klemme = {"n_wdg": _u["n_wdg"],
                   "Isc_klemme_A": round(Isc / _u["n_wdg"], 1),
                   "psi_pm_klemme_Wb": round(psi_pm * _u["n_wdg"], 4),
                   "Ld_klemme_mH": round(Ld * _u["n_wdg"] ** 2 * 1e3, 4),
                   "Lq_klemme_mH": round(Lq * _u["n_wdg"] ** 2 * 1e3, 4)}

    return {
        "Ld_mH":  round(Ld * 1e3, 4),
        "Lq_mH":  round(Lq * 1e3, 4),
        "xi":     round(xi, 2),
        "psi_pm_Wb": round(psi_pm, 4),
        "Isc_A":  round(Isc, 1),
        "mtpa":   mtpa,
        **_klemme,
        "demag": {
            "magnet_temp_C": round(magnet_temp_C, 1),
            "Br_T":          round(Br_T, 3),
            "B_operating_T": round(B_op, 3),
            "B_armature_T":  round(B_arm, 3),
            "margin_T":      round(margin, 3),
            "id_worstcase_A": round(id_pk, 0),
            "Hcj_T_kAm":     round(hcj_T_kAm, 1) if hcj_T_kAm is not None else None,
            "H_arm_kAm":     round(H_arm_kAm, 1),
            "cold_risk_m40C": bool(cold_risk),
            "demag_model":   demag_model,
            "risk":          bool(demag_risk),
        },
    }


def power_envelope(geom: dict, adv: dict, rpm_max: float,
                   T_rated_Nm: float = 0.0,
                   v_dc: float | None = None, i_max: float | None = None,
                   n_pts: int = 80) -> dict:
    """Torque/power over speed — the machine's CAPABILITY, not the demanded load.

    Answers "was kann die Maschine maximal?" from quantities that already exist:
    ψ_pm, Ld, Lq (``compute_advanced_em``) plus the two inverter limits. For every
    speed the best feasible operating point is searched on an (I_s, β) grid under

        |i| ≤ i_max                                        (current limit)
        ω_el·√((ψ + Ld·i_d)² + (Lq·i_q)²) ≤ v_dc/√3        (voltage limit)

    which reproduces the three classical regions on its own — constant torque below
    base speed, constant power in field weakening, MTPV roll-off at the top — with
    no case distinction in the code.

    Two envelopes are returned:
    * **peak** — everything the inverter allows (short-time, S2).
    * **continuous** — additionally capped at ``T_rated_Nm``, the cooling-limited
      S1 torque from ``ema_thermal.rated_torque``. Without it the "continuous"
      curve would just be the peak one.

    Scope, stated because the numbers look more precise than they are: the
    inductances are **unsaturated** (the FDM is linear), so the real peak torque at
    full current is lower; the currents share the **1 turn per slot** normalisation
    of ``Kt``/``psi_pm``; losses are not deducted (this is shaft-side
    electromagnetic power, not inverter input). ``rpm_max`` should be the
    structurally safe speed, so a rotor that cannot spin does not book power.
    """
    # Grenzen aus geom, auf die eine Windung bezogen -- dieselbe Bezugsgroesse wie
    # psi_pm, Ld und Lq, aus denen dieses Kennfeld gebaut wird. Ein Kennfeld gegen
    # andere Grenzen als der Betriebspunkt waere eine stille Luege, und das war der
    # Grund, aus dem die beiden Zahlen ueberhaupt an EINER Stelle standen.
    _u     = umrichter(geom, rpm_max)
    v_dc   = _u["v_dc_1t"] if v_dc is None else float(v_dc)
    i_max  = _u["i_max_1t"] if i_max is None else float(i_max)
    p      = int(geom["p"])
    psi    = float(adv.get("psi_pm_Wb") or 0.0)
    Ld     = float(adv.get("Ld_mH") or 0.0) / 1e3
    Lq     = float(adv.get("Lq_mH") or 0.0) / 1e3
    rpm_hi = float(rpm_max)
    if psi <= 0 or Ld <= 0 or Lq <= 0 or rpm_hi <= 0:
        return {"error": "Ld/Lq/psi_pm oder Drehzahlgrenze fehlen"}

    v_ph  = float(v_dc) / math.sqrt(3.0)                  # phase voltage limit [V_pk]
    # Grid fine enough that the field-weakening branch comes out smooth — a coarse
    # one shows a visible staircase in the chart (each step = one grid cell).
    betas = np.radians(np.linspace(0.0, 90.0, 181))
    amps  = np.linspace(0.0, float(i_max), 161)[1:]       # skip Is=0
    IS, BE = np.meshgrid(amps, betas, indexing="ij")
    id_g, iq_g = -IS * np.sin(BE), IS * np.cos(BE)
    T_g   = 1.5 * p * (psi * iq_g + (Ld - Lq) * id_g * iq_g)
    # flux-linkage magnitude is speed-independent → compute once, scale by ω_el
    flux  = np.hypot(psi + Ld * id_g, Lq * iq_g)

    rpms  = np.linspace(max(1.0, rpm_hi / n_pts), rpm_hi, n_pts)
    T_pk, T_co = [], []
    for rpm in rpms:
        w_el = 2 * math.pi * rpm / 60.0 * p
        ok   = (w_el * flux <= v_ph) & (T_g > 0)
        T_pk.append(float(T_g[ok].max()) if ok.any() else 0.0)
        ok_c = ok & (T_g <= T_rated_Nm) if T_rated_Nm > 0 else ok
        T_co.append(float(T_g[ok_c].max()) if ok_c.any() else 0.0)

    w_mech = 2 * math.pi * rpms / 60.0
    P_pk   = np.asarray(T_pk) * w_mech
    P_co   = np.asarray(T_co) * w_mech
    k_pk   = int(np.argmax(P_pk))
    k_co   = int(np.argmax(P_co))
    T0     = float(np.max(T_pk))
    # base speed = last point still holding (essentially) the full stall torque
    i_base = int(np.max(np.where(np.asarray(T_pk) >= 0.98 * T0)[0])) if T0 > 0 else 0

    return {
        "rpm":            [round(float(r)) for r in rpms],
        "T_peak_Nm":      [round(t, 1) for t in T_pk],
        "T_cont_Nm":      [round(t, 1) for t in T_co],
        "P_peak_kW":      [round(float(x) / 1e3, 2) for x in P_pk],
        "P_cont_kW":      [round(float(x) / 1e3, 2) for x in P_co],
        "P_max_kW":       round(float(P_pk[k_pk]) / 1e3, 1),
        "P_max_rpm":      round(float(rpms[k_pk])),
        "P_cont_max_kW":  round(float(P_co[k_co]) / 1e3, 1),
        "P_cont_max_rpm": round(float(rpms[k_co])),
        "T_peak_max_Nm":  round(T0, 1),
        "T_rated_Nm":     round(float(T_rated_Nm), 1),
        "rpm_base":       round(float(rpms[i_base])),
        "rpm_max":        round(rpm_hi),
        # Angezeigt werden die Klemmenwerte -- die stehen am Umrichter. Gerechnet
        # wurde mit den auf eine Windung bezogenen; beide stehen da, sonst ist nicht
        # zu erkennen, welche Wicklung gemeint ist.
        "v_dc_V":         round(_u["v_dc_V"]),
        "i_max_A":        round(_u["i_max_A"]),
        "v_dc_1t_V":      round(float(v_dc), 2),
        "i_max_1t_A":     round(float(i_max), 1),
        "n_wdg":          _u["n_wdg"],
        # Which limit actually binds the continuous curve: with generous cooling the
        # inverter current runs out first, and then "Dauer" == "Spitze" — worth
        # saying out loud, otherwise two identical curves look like a bug.
        "cont_limited_by": ("kuehlung" if 0 < T_rated_Nm < T0 else "strom"),
        # true when the speed window itself is the binding limit: power still rising
        # at the last point, i.e. the structural cap cuts the constant-power region
        "limited_by_rpm": bool(P_pk[-1] >= 0.995 * P_pk.max()),
    }


def _saturate_field(mu_base, J, geom, sc, ctr, N, target_peak_T,
                    iters: int = 24, P: float = 8.0, relax: float = 0.15,
                    tol: float = 0.01, ramp: int = 12, info: dict | None = None):
    """Nonlinear B-H saturation pass for the DISPLAY field — damped fixed point.

    The base FDM is linear (constant µr=500), so iron shows unphysical >2 T. This
    pass lowers µ where the physically-scaled |B| exceeds the steel knee
    ``B_SAT_IRON`` (Fröhlich-type law), so flux redistributes as real iron would.
    Returns ``(A_raw, phys_scale)`` — the caller multiplies by ``phys_scale`` for
    Tesla. Iron cells only (µ_base>1.5). ``(None, None)`` on failure, so the caller
    keeps the linear field.

    **Why the naive form did not converge (measured 2026-08-13).** The predecessor
    ran 4 undamped steps, relaxing µ arithmetically and re-deriving the calibration
    from the air-gap peak every step. That is a limit cycle, not slow convergence:
    p98(iron) came out 11,97 / 5,52 / 2,80 / 2,19 / 1,94 T at iters = 1/2/3/4/6 and
    kept moving, the maximum wandered non-monotonically (111 / 34 / 12 / 14 / 16 T).
    Three separate causes, all fixed here:

    1. **Overshoot on the first step.** Applying the Fröhlich law to the LINEAR field
       (iron at 3…18 T, i.e. ratio ≫ 1) collapses essentially all iron to µ≈3 in one
       step — the machine becomes "all air" and the iteration never recovers. Cured
       by a homotopy: the effective knee starts at 8·B_SAT_IRON and falls
       geometrically to the true value over ``ramp`` steps, so each step is a small
       perturbation of the previous solution.
    2. **Arithmetic relaxation is asymmetric.** µ spans 1…500, so ``0.5·µ + 0.5·µ_t``
       is dominated by the larger value: gentle downwards, violent upwards; relaxing
       ν = 1/µ is exactly the other way round. Relaxation is therefore done in
       **log µ** (geometric mean), which damps both directions equally.
    3. **The calibration was inside the loop.** ``scale = target/peak`` re-pinned the
       air-gap peak every step. But saturation genuinely moves that peak — and by a
       lot: the raw peak rises ~4× (4,6 → 19) once the bridges stop shorting the
       magnet, which is the physically correct behaviour of an IPM rotor. Re-pinning
       it each step closes a positive feedback loop (more saturation → lower peak →
       larger scale → more saturation). The calibration is kept — the display must
       stay anchored to `_analytical_Bgap` like everything else in this module — but
       it is now relaxed in **log scale** with the same weight, which damps the loop
       instead of driving it.

    Cost: convergence needs ~20 steps instead of 4, i.e. ~4× the solves. Callers that
    only need a quick picture can lower ``iters``; ``info`` reports what was actually
    achieved so nobody has to guess again.
    """
    try:
        iron = mu_base > 1.5
        lbl  = _material_labels(mu_base)   # from the LINEAR mu — mu itself changes below
        mu   = mu_base.copy()
        # Still the LINEAR mu here, shared with run_em_analysis's own solves at this
        # rotor angle — so this one belongs in the cache. The iterates below do not.
        A    = _solve_fdm(mu, J)
        Br, _bt, _th, _bx, _by = _sample_airgap(A, geom, sc, ctr, N, mu=mu_base)
        pk   = max(float(np.max(np.abs(Br))), 1e-9)
        log_s = math.log(max(target_peak_T, 1e-9) / pk)
        res, used, B_prev = float("inf"), 0, None
        for k in range(max(1, iters)):
            used = k + 1
            # Homotopie: Knie startet hoch (kaum Sättigung) und fällt auf den echten Wert
            f = 8.0 ** (1.0 - min(k, ramp) / ramp) if ramp else 1.0
            # Material-aware curl: with the plain central difference the boundary
            # cells read several times the true |B|, the Fröhlich law then knocks mu
            # down there, and the pass "saturates" cells that were never saturated.
            Bmag = np.hypot(*_curl_a(A, lbl))
            ratio  = np.clip(Bmag * math.exp(log_s) / max(B_SAT_IRON * f, 1e-3), 0.0, 50.0)
            mu_tgt = 1.0 + (MU_R_IRON - 1.0) / (1.0 + ratio ** P)
            mu_upd = np.where(iron,
                              np.exp((1.0 - relax) * np.log(mu) + relax * np.log(mu_tgt)),
                              mu_base)
            if not np.all(np.isfinite(mu_upd)):
                break
            mu = mu_upd.astype(np.float32)
            A  = _solve_fdm(mu, J, cache=False)
            Br, _bt, _th, _bx, _by = _sample_airgap(A, geom, sc, ctr, N, mu=mu_base)
            pk = max(float(np.max(np.abs(Br))), 1e-9)
            log_t = math.log(max(target_peak_T, 1e-9) / pk)
            log_s = (1.0 - relax) * log_s + relax * log_t
            # Residuum = relative Aenderung des ANGEZEIGTEN Feldes im Eisen. Eine
            # Maximumsnorm auf log(mu) waere zu streng: einzelne Zellen kippen am
            # Knie hin und her, waehrend das Bild laengst steht. Gemessen wird also
            # das, was der Nutzer sieht.
            B_now = np.hypot(*_curl_a(A, lbl)) * math.exp(log_s)
            if B_prev is not None:
                d = B_now[iron] - B_prev[iron]
                res = float(np.linalg.norm(d) / max(np.linalg.norm(B_now[iron]), 1e-30))
            B_prev = B_now
            if f <= 1.0 and res < tol:          # erst nach Ende der Homotopie abbrechen
                break
        if info is not None:
            info.update(iters=used, residual=res, converged=bool(res < tol))
        return A, math.exp(log_s)
    except Exception:
        return None, None


def run_em_analysis(geom: dict, N: int = 150, rotor_angle: float = 0.0,
                    iq: float = 0.0, id_: float = 0.0,
                    axial_mm: float | None = None,
                    fdm_iters: int | None = None,
                    sf_ref: float | None = None,
                    saturate: bool = False) -> dict:
    """Full EM analysis: FDM solve + calibrated physical quantities.

    axial_mm  : stack length [mm] for geometry-accurate Kt/EMK; without it
                ``geom["axialLen"]``, sonst 80 mm (s. ``stapellaenge_m``).
    fdm_iters : SOR iterations; None → default (180 for static, pass 120 for animation).
    sf_ref    : pre-computed calibration factor [T/rel.unit] from an OC run.
                Pass this for physically correct amplitude when stator currents are present:
                sf_ref = run_em_analysis(geom, N, iq=0, id_=0, ...)["sf_ref"]
                Without sf_ref the loaded case re-calibrates from its own peak, which
                removes the amplitude effect of armature reaction (ok for pattern vis only).

    Returns a dict with:
      - A, Bx, By  : 2-D numpy arrays (relative units, for plotting)
      - Br_gap, Bt_gap, theta : 1-D arrays along air gap [T physical]
      - performance : dict of key EM numbers
      - sf_ref     : calibration factor for use in subsequent loaded runs
      - scale, center, N : grid metadata
    """
    has_cur = (abs(iq) + abs(id_)) > 0.1
    mu, J_full, sc, ctr = _rasterise(geom, N, rotor_angle=rotor_angle, iq=iq, id_=id_)

    # The FV operator depends only on mu (geometry + rotor angle); the source J is
    # the RHS, so the field is LINEAR in J: A = A_magnet + A_stator.  The magnet
    # equivalent currents (dipolar curl-of-M) and the stator slot currents (net
    # current per slot) have very different field-transfer gains, so a single
    # shared calibration factor — tuned to the magnet — lets the stator field blow
    # up to >100 T and bury the magnets (or, when self-calibrated from the combined
    # peak, scales the magnets down to ~0).  We therefore solve the magnet and
    # stator parts separately (the 2nd solve re-uses the SAME cached factorisation,
    # so it is just a back-substitution) and scale each to its own analytical
    # air-gap target: magnets → _analytical_Bgap, armature → _analytical_Barm.
    if has_cur:
        _mu0, J_mag, _, _ = _rasterise(geom, N, rotor_angle=rotor_angle, iq=0.0, id_=0.0)
        J_stat = J_full - J_mag
        A_mag  = _solve_fdm(mu, J_mag) if fdm_iters is None else _solve_fdm(mu, J_mag, fdm_iters)
        A_stat = _solve_fdm(mu, J_stat) if fdm_iters is None else _solve_fdm(mu, J_stat, fdm_iters)
    else:
        A_mag  = _solve_fdm(mu, J_full) if fdm_iters is None else _solve_fdm(mu, J_full, fdm_iters)
        A_stat = None

    Br_m, Bt_m, th, Bx_m, By_m = _sample_airgap(A_mag, geom, sc, ctr, N, mu=mu)

    B_analytical = _analytical_Bgap(geom)
    pk_mag = float(np.max(np.abs(Br_m)))
    # sf_ref (when given) is the open-circuit MAGNET calibration from the static
    # run — keeps the magnet amplitude constant across animation frames.
    sf_mag = sf_ref if sf_ref is not None else (B_analytical / pk_mag if pk_mag > 1e-6 else 1.0)

    if A_stat is not None:
        Br_s, Bt_s, _th, Bx_s, By_s = _sample_airgap(A_stat, geom, sc, ctr, N, mu=mu)
        pk_stat = float(np.max(np.abs(Br_s)))
        B_arm   = _analytical_Barm(geom, math.hypot(iq, id_))
        sf_arm  = (B_arm / pk_stat) if pk_stat > 1e-6 else 0.0
    else:
        Br_s = Bt_s = Bx_s = By_s = 0.0
        sf_arm = 0.0

    Br_T = Br_m * sf_mag + Br_s * sf_arm
    Bt_T = Bt_m * sf_mag + Bt_s * sf_arm
    Bx_T = Bx_m * sf_mag + Bx_s * sf_arm
    By_T = By_m * sf_mag + By_s * sf_arm
    B_T  = np.hypot(Bx_T, By_T)
    # Combined calibrated vector potential for the field-line (iso-A) plot, so the
    # contours reflect the true magnet-vs-armature flux balance.
    A    = (A_mag * sf_mag + A_stat * sf_arm) if A_stat is not None else A_mag * sf_mag
    sf   = sf_mag

    # Optional nonlinear B-H pass for the DISPLAYED field: replaces the unphysical
    # linear >2 T iron spikes with a saturated, flux-redistributed map. The
    # quantitative air-gap arrays (Br_gap/Bt_gap → torque) keep the rigorous linear
    # split; only the display field (Bx_T/By_T/B_mag/A) is replaced, anchored to the
    # same air-gap radial peak so the amplitude stays consistent.
    if saturate:
        target = float(np.max(np.abs(Br_T)))
        A_nl, sc_nl = _saturate_field(mu, J_full, geom, sc, ctr, N, target)
        if A_nl is not None and sc_nl is not None:
            Bx_nl, By_nl = _curl_a(A_nl, _material_labels(mu))
            Bx_T = Bx_nl * sc_nl
            By_T = By_nl * sc_nl
            B_T  = np.hypot(Bx_T, By_T)
            A    = A_nl * sc_nl

    L_ax = stapellaenge_m(geom, axial_mm)
    perf = compute_performance(geom, B_analytical, axial_mm=axial_mm)

    # Maxwell-stress torque estimate from FDM (in physical units).
    #
    # NUR wenn der Luftspalt im Raster ueberhaupt aufgeloest ist. Sonst faellt
    # ``_sample_airgap`` fuer Bt auf exakt null zurueck (das 2x2-System ist
    # singulaer), und daraus wird ein Moment von exakt 0,0 Nm -- mit der Herkunft
    # ``fdm2d`` daneben, also aussehend wie ein gerechnetes Ergebnis. Gemessen am
    # 08.09.2026: an einer 280er-Maschine mit 0,7 mm Spalt ist das Band bei N=140
    # 0,0 und selbst bei N=800 nur 0,6 Bildpunkte breit -- gebraucht werden mehr
    # als 2,5. ``T_maxwell_Nm`` war dort also IMMER null, in jedem Projekt, bei
    # jeder Guetestufe. Dieselbe Falle wie die 0,0 Nm der ASM: eine Null liest
    # sich wie eine Messung. Jetzt steht ``None`` da und daneben, warum.
    R_gap_m  = r_gap_m(geom)
    band_px, aufgeloest = _AIRGAP_BAND_PX[0], bool(_AIRGAP_BAND_PX[1])
    if aufgeloest:
        T_maxwell = (2 * math.pi * R_gap_m * L_ax / MU0 *
                     float(np.mean(Br_T * Bt_T)))
        perf["T_maxwell_Nm"] = round(abs(T_maxwell), 1)
        perf["T_maxwell_grund"] = ""
    else:
        perf["T_maxwell_Nm"] = None
        perf["T_maxwell_grund"] = (
            f"nicht aufgeloest: das Luftband ist bei N={N} nur {band_px:.1f} "
            f"Bildpunkte breit, der Fit fuer die Tangentialkomponente braucht "
            f"mehr als 2,5 — ohne Bt gibt es kein Maxwell-Moment")

    return {
        "A":         A,
        "Bx":        Bx_T,
        "By":        By_T,
        "B_mag":     B_T,
        "mu":        mu,
        "Br_gap":    Br_T,
        "Bt_gap":    Bt_T,
        "theta":     th,
        "performance": perf,
        "sf_ref":    sf,          # calibration factor for re-use in loaded runs
        "scale":     sc,
        "center":    ctr,
        "N":         N,
        # Welchen Luftspalt dieses Netz WIRKLICH gerechnet hat. Nicht nur eine
        # Auskunft: solange die beiden Zahlen auseinanderliegen, ist jede aus
        # diesem Feld abgeleitete Groesse die einer anderen Maschine -- und das
        # muss dastehen, nicht in einer Konstanten verborgen sein.
        **luftspalt_im_netz(geom, N),
    }
