"""Leistungselektronik-Generator: leitet aus einem E-Maschinen-Projekt ein
vollständiges 3-Phasen-B6-Inverter-Projekt für den `platine-designer` ab.

Quelle der elektrischen Daten sind ausschließlich die gerechneten bzw. parametrierten
Werte des Motor-Projekts (``ema_umrichter.zerlegung``, ``meta.json``, ``results.json``):
- Zwischenkreisspannung V_DC, Modulstrom I_max, Scheinleistung S_kVA, Modulzahl k
- Polpaarzahl p & Höchstdrehzahl n_max -> elektrische Grundfrequenz f_el & Schaltfrequenz f_sw
- Stator-Außen-Ø & Paketlänge -> 3D-Rohranordnung (Platinen um Motorgehäuse) oder Linear-Gehäuse

Ausgabe ist ein sofort editierbares `platine-designer`-Paket:
- ``project_card`` (Ziel, Anforderungen, Normen, Wunschbauteile WB-01..WB-06 für V-Modell)
- ``design`` (3-Phasen B6-Brücke auf 3 Platinen P1/P2/P3 mit exakten 20-px-Pin-Verbindungen,
  geeignet für ``/designer/beautify_schematic``, ERC, PCB-Layout, KiCad 9/10, ngspice & ElmerFEM)
"""

from __future__ import annotations

import json
import math
import os
import re
from typing import Any


# Exakte Pin-Offsets aus sketch_to_prompt/designer_backend.py (20-px-Raster),
# damit jede Leitung präzise auf dem Ziel-Pin endet (ERC + beautify_schematic).
_PIN_OFFSETS: dict[str, dict[str, tuple[int, int]]] = {
    "PWR":     {"VCC": (0, 20)},
    "GND":     {"GND": (0, -20)},
    "R":       {"1": (-40, 0), "2": (40, 0)},
    "C":       {"1": (-40, 0), "2": (40, 0)},
    "FUSE":    {"1": (-40, 0), "2": (40, 0)},
    "SHUNT":   {"IN": (-40, 0), "OUT": (40, 0)},
    "TEMP":    {"T+": (-40, 0), "T-": (40, 0)},
    "MOSFET":  {"G": (-40, 20), "D": (20, -40), "S": (20, 40)},
    "DRV":     {
        "INA": (-60, -20), "INB": (-60, 0), "GND": (-60, 20),
        "OUTA": (60, -20), "OUTB": (60, 0), "VEE": (60, 20),
    },
    "ISO":     {
        "IN+": (-60, -20), "IN-": (-60, 20),
        "OUT+": (60, -20), "OUT-": (60, 20),
    },
    "DCDC":    {
        "VIN+": (-60, -20), "VIN-": (-60, 20),
        "VOUT+": (60, -20), "VOUT-": (60, 20),
    },
    "CURR":    {
        "IP+": (-60, -20), "IP-": (-60, 20),
        "OUT": (60, -20), "GND": (60, 20),
    },
    "HV_CONN": {"HV1": (40, -20), "HV2": (40, 20)},
    "CONN":    {"1": (40, -20), "2": (40, 0), "3": (40, 20), "4": (40, 40)},
    "BUS":     {"B0": (40, -20), "B1": (40, 0), "B2": (40, 20), "GND": (40, 40)},
}


def _mcu_pin_offsets(pin_count: int = 20) -> dict[str, tuple[int, int]]:
    """Pin-Koordinaten für MCU (exakt analog designer_backend._mcu_pins)."""
    left = [
        "VDD", "GND", "CAN_H", "CAN_L", "NRST", "SWDIO", "SWCLK", "BOOT0",
        "I2C_SDA", "I2C_SCL", "SPI_SCK", "SPI_MISO", "SPI_MOSI", "SPI_CS", "OSC_IN", "OSC_OUT",
    ]
    right = [
        "PWM1", "PWM2", "ADC1", "EN", "PWM3", "PWM4", "ADC2", "ADC3",
        "DAC1", "INT1", "UART_TX", "UART_RX", "FAULT", "RDY", "GPIO1", "GPIO2",
    ]
    half = max(2, pin_count // 2)
    top_y = -((half - 1) * 20) // 2
    top_y = int(round(top_y / 20.0)) * 20
    out: dict[str, tuple[int, int]] = {}
    for i in range(min(half, len(left))):
        out[left[i]] = (-60, top_y + i * 20)
    for i in range(min(half, len(right))):
        out[right[i]] = (60, top_y + i * 20)
    return out


def _spg_klasse(v_dc: float, i_max: float) -> dict[str, Any]:
    """Wählt Spannungsklasse, Halbleiter, Treiber, DC-Link & Isolationsabstand."""
    i_fuse = int(math.ceil(max(20.0, i_max * 1.25) / 10.0) * 10)
    shunt_val = "0m5R" if i_max >= 200 else ("1mR" if i_max >= 80 else "2mR")
    if v_dc <= 100.0:
        return {
            "klasse": "LV (≤ 100 V)",
            "fet": "IPT015N10N5 (100V Si)",
            "drv": "UCC21520 (Iso-DRV)",
            "rg": "4R7",
            "dclink": "470uF/100V",
            "dcdc": f"{int(round(v_dc))}V/12V",
            "fuse": f"{i_fuse}A/100V",
            "shunt": shunt_val,
            "clearance_mm": 2.0,
            "f_sw_kHz": 25.0,
            "norms": "IEC 60664-1, IPC-2152, ISO 16750",
            "pcb_alias_hv": "phoenix_508",
        }
    if v_dc <= 550.0:
        return {
            "klasse": "HV-400V",
            "fet": "IMZA65R027M1H (650V SiC)",
            "drv": "UCC21520 (5.7kV Iso)",
            "rg": "10R",
            "dclink": "220uF/500V Film",
            "dcdc": f"{int(round(v_dc))}V/15V",
            "fuse": f"{i_fuse}A/500V",
            "shunt": shunt_val,
            "clearance_mm": 4.5,
            "f_sw_kHz": 16.0,
            "norms": "IEC 60664-1, UN R100, IPC-2152, ISO 26262, IEC 61800-5-1",
            "pcb_alias_hv": "hv_pc4",
        }
    return {
        "klasse": "HV-800V",
        "fet": "IMZA120R020M1H (1200V SiC)",
        "drv": "UCC21750 (5.7kV DESAT)",
        "rg": "10R",
        "dclink": "150uF/900V Film",
        "dcdc": f"{int(round(v_dc))}V/15V",
        "fuse": f"{i_fuse}A/1000V",
        "shunt": shunt_val,
        "clearance_mm": 8.0,
        "f_sw_kHz": 20.0,
        "norms": "IEC 60664-1 (800V), UN R100, IPC-2152, ISO 26262, IEC 61800-5-1",
        "pcb_alias_hv": "hv_pc4",
    }


def _extract_motor_specs(project_dir: str, project_id: str) -> dict[str, Any]:
    """Liest Motor- und Umrichter-Eckdaten aus dem CAE-Projekt."""
    meta, res = {}, {}
    mp = os.path.join(project_dir, "meta.json")
    rp = os.path.join(project_dir, "results.json")
    if os.path.isfile(mp):
        try:
            with open(mp, encoding="utf-8") as f:
                meta = json.load(f) or {}
        except (OSError, ValueError):
            pass
    if os.path.isfile(rp):
        try:
            with open(rp, encoding="utf-8") as f:
                res = json.load(f) or {}
        except (OSError, ValueError):
            pass

    geom = meta.get("geom") or (meta.get("payload") or {}).get("geom") or {}
    payload = meta.get("payload") or {}
    summ = res.get("summary") or {}

    rpm_max = float(summ.get("max_safe_rpm") or geom.get("rpm_to") or payload.get("rpm_to") or 12000.0)
    p_pairs = max(1, int(geom.get("p") or 4))
    slots = int(geom.get("slots") or 48)
    stator_od = float(geom.get("statorOD") or 200.0)
    axial_len = float(meta.get("axial_len") or geom.get("axialLen") or 120.0)
    shaft_d = float(geom.get("shaftD") or 40.0)
    cooling = str(meta.get("cooling") or payload.get("cooling") or "water")

    # Einheitliche Umrichter-Zerlegung aus ema_umrichter (EINE Quelle)
    zerl: dict[str, Any] = {}
    try:
        import ema_umrichter
        zerl = ema_umrichter.zerlegung(geom, rpm_max=rpm_max)
    except Exception:
        zerl = {}

    v_mod = float(
        zerl.get("v_modul_V")
        or geom.get("inverterVdc")
        or payload.get("v_dc")
        or (payload.get("inverter") or {}).get("v_dc")
        or 400.0
    )
    i_mod = float(
        zerl.get("i_modul_A")
        or geom.get("inverterImax")
        or payload.get("i_max")
        or (payload.get("inverter") or {}).get("i_max")
        or 400.0
    )
    k_mod = int(zerl.get("k") or geom.get("inverterAnzahl") or 1)
    topo = str(zerl.get("topologie") or geom.get("inverterTopologie") or "verschachtelt")
    s_mod = float(zerl.get("S_modul_kVA") or round(math.sqrt(3.0) * v_mod * i_mod / 2000.0, 1))
    s_ges = float(zerl.get("S_gesamt_kVA") or round(s_mod * k_mod, 1))
    f_el_hz = round(p_pairs * rpm_max / 60.0, 1)

    return {
        "project_id": project_id,
        "label": str(meta.get("label") or project_id),
        "p_pairs": p_pairs,
        "poles": 2 * p_pairs,
        "slots": slots,
        "statorOD_mm": stator_od,
        "axialLen_mm": axial_len,
        "shaftD_mm": shaft_d,
        "cooling": cooling,
        "rpm_max": rpm_max,
        "f_el_Hz": f_el_hz,
        "k_module": k_mod,
        "topologie": topo,
        "v_dc_V": v_mod,
        "i_max_A": i_mod,
        "S_modul_kVA": s_mod,
        "S_gesamt_kVA": s_ges,
        "P_max_kW": summ.get("P_max_kW"),
        "T_peak_max_Nm": summ.get("T_peak_max_Nm"),
    }


def _build_arrangement(specs: dict[str, Any], layout_mode: str = "tube_radial") -> dict[str, Any]:
    """Erzeugt die 3-Platinen-Anordnung (P1 HV-ZK, P2 B6-Leistungsstufe, P3 Controller)."""
    mode = layout_mode if layout_mode in ("tube_radial", "linear", "stack") else "tube_radial"
    od = max(40.0, round(float(specs["statorOD_mm"]), 1))
    length = max(80.0, min(240.0, round(float(specs["axialLen_mm"]), 1)))
    gap = 6.0
    r_mount = od / 2.0 + gap
    board_len = max(100.0, min(180.0, round(length, 1)))
    # Breite passt an Sehne bei 3 Platinen um den Umfang (geklemmt auf sinnvolle PCB-Breite)
    chord_w = round(max(60.0, min(110.0, 2.0 * r_mount * math.sin(math.pi / 3.0) * 0.72)), 1)

    defs = [
        ("P1", "HV-Zwischenkreis & DC/DC", 90),
        ("P2", "3-Phasen B6-Leistungsstufe (U/V/W)", 330),
        ("P3", "FOC-Controller STM32, CAN-FD & Resolver", 210),
    ]
    boards = []
    for idx, (name, role, ang) in enumerate(defs):
        if mode == "tube_radial":
            rad = math.radians(ang)
            x_mm = round(r_mount * math.cos(rad), 2)
            y_mm = round(-r_mount * math.sin(rad), 2)
        elif mode == "linear":
            x_mm = round((idx - 1) * (board_len + 12.0), 2)
            y_mm = 0.0
        else:  # stack
            x_mm = 0.0
            y_mm = round(idx * 25.0, 2)
        boards.append({
            "name": name,
            "role": role,
            "shape": "rect",
            "length_mm": board_len,
            "width_mm": chord_w,
            "diameter_mm": round(od + 20.0, 1),
            "inner_d_mm": 0,
            "contour_mm": [],
            "angle_deg": ang,
            "x_mm": x_mm,
            "y_mm": y_mm,
        })

    return {
        "layout_mode": mode,
        "tube": {"od_mm": od, "length_mm": length, "air_gap_mm": gap},
        "connector_type": (
            "Eckverbinder 90°/120° (Board-to-Board)"
            if mode == "tube_radial" else "HV/LV Board-to-Board Stecker"
        ),
        "boards": boards,
    }


def build_inverter_project(
    project_dir: str,
    project_id: str,
    *,
    layout_mode: str = "tube_radial",
    project_name: str | None = None,
) -> dict[str, Any]:
    """Baut das komplette Leistungselektronik-Projekt (Projektkarte + B6-Schaltplan + Anordnung)."""
    specs = _extract_motor_specs(project_dir, project_id)
    cls = _spg_klasse(specs["v_dc_V"], specs["i_max_A"])
    f_sw = max(cls["f_sw_kHz"], round(max(10.0, specs["f_el_Hz"] * 15.0 / 1000.0), 1))
    v_label = f"HV_{int(round(specs['v_dc_V']))}V"

    slug_src = project_name or f"inverter_{project_id}"
    safe_name = re.sub(r"[^A-Za-z0-9_-]+", "_", slug_src).strip("_")[:64] or "inverter_motor"

    # ── Komponenten & exakte Pin-Verbindungen auf 20-px-Raster ──────────────
    comps: list[dict[str, Any]] = []
    comp_map: dict[str, dict[str, Any]] = {}
    wires: list[dict[str, Any]] = []
    w_idx = 0

    def add_comp(cid: str, ctype: str, ref: str, val: str, x: int, y: int,
                 board: str, note: str = "", **extra) -> dict[str, Any]:
        c = {"id": cid, "type": ctype, "ref": ref, "val": val,
             "x": x, "y": y, "rot": 0, "board": board, "note": note}
        c.update(extra)
        comps.append(c)
        comp_map[ref] = c
        return c

    def pin_xy(ref: str, pin_name: str) -> tuple[int, int]:
        c = comp_map[ref]
        t = c["type"]
        if t == "MCU":
            offs = _mcu_pin_offsets(int(c.get("pin_count") or 16))
        else:
            offs = _PIN_OFFSETS[t]
        dx, dy = offs[pin_name]
        return c["x"] + dx, c["y"] + dy

    def connect(ref1: str, pin1: str, ref2: str, pin2: str,
                net: str, width: float = 0.5, layer: str = "F.Cu") -> None:
        nonlocal w_idx
        x1, y1 = pin_xy(ref1, pin1)
        x2, y2 = pin_xy(ref2, pin2)
        if x1 == x2 and y1 == y2:
            return
        if x1 == x2 or y1 == y2:
            w_idx += 1
            wires.append({"id": f"w{w_idx}", "x1": x1, "y1": y1, "x2": x2, "y2": y2,
                          "net": net, "layer": layer, "width": width})
        else:
            # Orthogonale L-Verbindung (beautify_schematic optimiert anschließend)
            w_idx += 1
            wires.append({"id": f"w{w_idx}", "x1": x1, "y1": y1, "x2": x2, "y2": y1,
                          "net": net, "layer": layer, "width": width})
            w_idx += 1
            wires.append({"id": f"w{w_idx}", "x1": x2, "y1": y1, "x2": x2, "y2": y2,
                          "net": net, "layer": layer, "width": width})

    # ── Platine P1: HV-Zwischenkreis, Sicherung, Shunt & Treiber-DC/DC ──────
    add_comp("inv_jdc", "HV_CONN", "J_DC", f"DC_IN {int(round(specs['v_dc_V']))}V", 80, 140, "P1",
             "HV-DC-Eingang", pcb_alias=cls["pcb_alias_hv"], pin_count=2)
    add_comp("inv_f1", "FUSE", "F1", cls["fuse"], 220, 120, "P1", "HV-Hauptsicherung")
    add_comp("inv_sh1", "SHUNT", "SH1", cls["shunt"], 360, 120, "P1", "DC-Bus-Strommessung")
    add_comp("inv_pwr1", "PWR", "PWR1", v_label, 480, 80, "P1", "HV-Zwischenkreis (+)")
    add_comp("inv_c1", "C", "C1", cls["dclink"], 480, 200, "P1", "DC-Link Folienkondensator 1")
    add_comp("inv_c2", "C", "C2", cls["dclink"], 480, 280, "P1", "DC-Link Folienkondensator 2")
    add_comp("inv_ps1", "DCDC", "PS1", cls["dcdc"], 660, 160, "P1", "Isoliertes Gate-Treiber-Netzteil")
    add_comp("inv_gnd1", "GND", "GND1", "HV_GND", 220, 260, "P1", "HV-Zwischenkreis (-)")

    connect("J_DC", "HV1", "F1", "1", "HV_IN", width=2.0)
    connect("F1", "2", "SH1", "IN", "HV_FUSED", width=2.0)
    connect("SH1", "OUT", "PWR1", "VCC", "HV_BUS", width=2.0)
    connect("PWR1", "VCC", "C1", "1", "HV_BUS", width=2.0)
    connect("PWR1", "VCC", "C2", "1", "HV_BUS", width=2.0)
    connect("PWR1", "VCC", "PS1", "VIN+", "HV_BUS", width=1.2)
    connect("J_DC", "HV2", "GND1", "GND", "HV_GND", width=2.0)
    connect("C1", "2", "GND1", "GND", "HV_GND", width=2.0)
    connect("C2", "2", "GND1", "GND", "HV_GND", width=2.0)
    connect("PS1", "VIN-", "GND1", "GND", "HV_GND", width=1.2)

    # ── Platine P3: FOC-Controller (STM32G474), CAN-FD (ISO) & Resolver ─────
    add_comp("inv_bus1", "BUS", "BUS1", "CAN_FD", 80, 560, "P3", "Fahrzeug-CAN-FD", pin_count=4)
    add_comp("inv_iso1", "ISO", "U_ISO", "ISO1042", 260, 560, "P3", "Isolierter CAN-FD-Transceiver")
    add_comp("inv_mcu1", "MCU", "U1", "STM32G474", 480, 560, "P3",
             f"FOC-Controller ({f_sw:.0f} kHz PWM)", pin_count=26)
    add_comp("inv_jres", "CONN", "J_RES", "Resolver_SinCos", 260, 700, "P3",
             "Rotorlagegeber (Resolver / SinCos)", pcb_alias="jst_xh", pin_count=4)
    add_comp("inv_pwr2", "PWR", "PWR2", "+3V3", 400, 400, "P3", "Logik-Versorgung +3,3 V")
    add_comp("inv_gnd2", "GND", "GND2", "LV_GND", 360, 460, "P3", "Logik-Masse (galvanisch getrennt)")

    connect("BUS1", "B0", "U_ISO", "IN+", "CAN_H_EXT", width=0.4)
    connect("BUS1", "B1", "U_ISO", "IN-", "CAN_L_EXT", width=0.4)
    connect("U_ISO", "OUT+", "U1", "CAN_H", "CAN_H", width=0.4)
    connect("U_ISO", "OUT-", "U1", "CAN_L", "CAN_L", width=0.4)
    connect("PWR2", "VCC", "U1", "VDD", "+3V3", width=0.5)
    connect("GND2", "GND", "U1", "GND", "LV_GND", width=0.5)
    connect("PS1", "VOUT-", "GND2", "GND", "LV_GND", width=0.5)
    connect("J_RES", "1", "U1", "SPI_SCK", "RES_CLK", width=0.35)
    connect("J_RES", "2", "U1", "SPI_MISO", "RES_SIN", width=0.35)
    connect("J_RES", "3", "U1", "SPI_MOSI", "RES_COS", width=0.35)
    connect("J_RES", "4", "GND2", "GND", "LV_GND", width=0.4)

    # ── Platine P2: 3-Phasen B6-Leistungsstufe (Phasen U, V, W) ─────────────
    phasen = [
        ("U", 160, "PWM1", "PWM2", "ADC1", "1"),
        ("V", 440, "PWM3", "PWM4", "ADC2", "2"),
        ("W", 720, "DAC1", "INT1", "ADC3", "3"),
    ]
    add_comp("inv_jmot", "CONN", "J_MOT", f"MOTOR_UVW ({int(round(specs['i_max_A']))}A)", 1520, 440, "P2",
             f"3-Phasen-Motorabgang ({specs['poles']}p/{specs['slots']}N)",
             pcb_alias=cls["pcb_alias_hv"], pin_count=4)
    add_comp("inv_th1", "TEMP", "TH1", "NTC_10k", 1360, 880, "P2", "Kühlkörper- / SiC-Temperaturfühler")
    connect("TH1", "T+", "U1", "FAULT", "ADC_TEMP", width=0.35)
    connect("TH1", "T-", "GND2", "GND", "LV_GND", width=0.35)
    connect("J_MOT", "4", "GND1", "GND", "HV_GND", width=1.2)

    for ph, y0, mcu_p_hi, mcu_p_lo, mcu_adc, mot_pin in phasen:
        drv_ref = f"U_DRV_{ph}"
        rgh_ref = f"R_G{ph}H"
        rgl_ref = f"R_G{ph}L"
        qh_ref  = f"Q_{ph}H"
        ql_ref  = f"Q_{ph}L"
        is_ref  = f"I_{ph}"

        add_comp(f"inv_drv_{ph.lower()}", "DRV", drv_ref, cls["drv"], 860, y0 + 60, "P2",
                 f"Isolierter Halbbrücken-Treiber Phase {ph}")
        add_comp(f"inv_rgh_{ph.lower()}", "R", rgh_ref, cls["rg"], 1020, y0 + 20, "P2",
                 f"Gate-Widerstand High-Side {ph}")
        add_comp(f"inv_rgl_{ph.lower()}", "R", rgl_ref, cls["rg"], 1020, y0 + 100, "P2",
                 f"Gate-Widerstand Low-Side {ph}")
        add_comp(f"inv_qh_{ph.lower()}", "MOSFET", qh_ref, cls["fet"], 1160, y0, "P2",
                 f"High-Side Schalter Phase {ph}")
        add_comp(f"inv_ql_{ph.lower()}", "MOSFET", ql_ref, cls["fet"], 1160, y0 + 120, "P2",
                 f"Low-Side Schalter Phase {ph}")
        add_comp(f"inv_is_{ph.lower()}", "CURR", is_ref, f"ACS_Hall_{int(round(specs['i_max_A']))}A",
                 1360, y0 + 60, "P2", f"Phasenstromsensor Phase {ph}")

        # Ansteuerung MCU -> Treiber -> Gate -> MOSFET
        connect("U1", mcu_p_hi, drv_ref, "INA", f"PWM_{ph}H", width=0.35)
        connect("U1", mcu_p_lo, drv_ref, "INB", f"PWM_{ph}L", width=0.35)
        connect(drv_ref, "GND", "GND2", "GND", "LV_GND", width=0.4)
        connect(drv_ref, "VEE", "GND1", "GND", "HV_GND", width=0.5)
        connect(drv_ref, "OUTA", rgh_ref, "1", f"DRV_{ph}H", width=0.6)
        connect(rgh_ref, "2", qh_ref, "G", f"GATE_{ph}H", width=0.6)
        connect(drv_ref, "OUTB", rgl_ref, "1", f"DRV_{ph}L", width=0.6)
        connect(rgl_ref, "2", ql_ref, "G", f"GATE_{ph}L", width=0.6)

        # Leistungspfad HV_BUS -> High-Side -> PHASE -> Stromsensor -> MOTOR / Low-Side -> HV_GND
        connect("PWR1", "VCC", qh_ref, "D", "HV_BUS", width=2.0)
        connect(qh_ref, "S", ql_ref, "D", f"PHASE_{ph}", width=2.0)
        connect(ql_ref, "S", "GND1", "GND", "HV_GND", width=2.0)
        connect(qh_ref, "S", is_ref, "IP+", f"PHASE_{ph}", width=2.0)
        connect(is_ref, "IP-", "J_MOT", mot_pin, f"MOTOR_{ph}", width=2.0)
        connect(is_ref, "OUT", "U1", mcu_adc, f"ADC_I{ph}", width=0.35)
        connect(is_ref, "GND", "GND2", "GND", "LV_GND", width=0.4)

    arrangement = _build_arrangement(specs, layout_mode=layout_mode)

    # ── V-Modell Projektkarte für den Platinendesigner ──────────────────────
    mod_txt = (
        f"{specs['k_module']} parallele Module ({specs['topologie']}, n-1-fähig; "
        f"je Modul {specs['S_modul_kVA']} kVA, gesamt {specs['S_gesamt_kVA']} kVA)"
        if specs["k_module"] > 1 else f"1 Modul ({specs['S_modul_kVA']} kVA)"
    )
    card = {
        "name": safe_name,
        "goal": (
            f"3-Phasen-Leistungselektronik (B6-Traktionsinverter, {cls['klasse']}) für "
            f"E-Maschine '{specs['label']}' ({specs['poles']}p/{specs['slots']}N, "
            f"Ø{specs['statorOD_mm']:.0f}×{specs['axialLen_mm']:.0f} mm)."
        ),
        "requirements": "\n".join([
            f"- Zwischenkreisspannung je Modul: {specs['v_dc_V']:.0f} V DC ({cls['klasse']})",
            f"- Maximaler Phasenstrom je Modul: {specs['i_max_A']:.0f} A (Scheinleistung: {mod_txt})",
            f"- Elektrische Grundfrequenz f_el = {specs['f_el_Hz']} Hz @ {specs['rpm_max']:.0f} 1/min → Schaltfrequenz f_sw ≥ {f_sw:.0f} kHz",
            f"- HV/LV-Luft- und Kriechstrecke ≥ {cls['clearance_mm']} mm (IEC 60664-1)",
            f"- 3-Platinen-Architektur (P1 HV-ZK/DC-DC, P2 B6-Leistungsstufe U/V/W, P3 FOC-Controller/CAN-FD/Resolver)",
            f"- Kühlung / Umgebung: {specs['cooling']}, T_max Halbleiter ≤ 150 °C (SiC-Sperrschicht ≤ 175 °C)",
            f"- Bauraum-Referenz Motor: Stator-Außen-Ø {specs['statorOD_mm']:.0f} mm, Paketlänge {specs['axialLen_mm']:.0f} mm ({layout_mode})",
        ]),
        "norms": cls["norms"],
        "parts": (
            f"6x {cls['fet']}, 3x {cls['drv']}, 1x STM32G474, 1x ISO1042, "
            f"3x Phasenstromsensor, 2x {cls['dclink']}, 1x {cls['dcdc']}, 1x {cls['fuse']}"
        ),
        "wish_parts": [
            {"id": "WB-01", "name": cls["fet"], "category": "Leistungshalbleiter",
             "spec": f"6x B6-Brücke für {specs['v_dc_V']:.0f} V / {specs['i_max_A']:.0f} A", "priority": "Muss"},
            {"id": "WB-02", "name": cls["drv"], "category": "Gate-Treiber",
             "spec": "3x isolierter Halbbrücken-Treiber (5,7 kVrms)", "priority": "Muss"},
            {"id": "WB-03", "name": cls["dclink"], "category": "Zwischenkreis",
             "spec": f"Folienkondensator-Bank für {specs['v_dc_V']:.0f} V DC", "priority": "Muss"},
            {"id": "WB-04", "name": "STM32G474", "category": "Controller",
             "spec": f"FOC-MCU mit HRTIM für {f_sw:.0f} kHz 6-Kanal-PWM", "priority": "Muss"},
            {"id": "WB-05", "name": "ISO1042", "category": "Kommunikation",
             "spec": "Isolierter CAN-FD-Transceiver", "priority": "Muss"},
            {"id": "WB-06", "name": "NTC 10k + Resolver-Interface", "category": "Sensorik",
             "spec": "Kühlkörper-Überwachung & Rotorlageerfassung", "priority": "Soll"},
        ],
    }

    design = {
        "project_name": safe_name,
        "kicad_version": "10",
        "source_motor_project": project_id,
        "motor_specs": specs,
        "inverter_class": cls,
        "arrangement": arrangement,
        "components": comps,
        "wires": wires,
        "junctions": [],
    }

    return {
        "project_name": safe_name,
        "specs": specs,
        "inverter_class": cls,
        "f_sw_kHz": f_sw,
        "card": card,
        "design": design,
    }


# ═══════════════════════════════════════════════════════════════════════════
# Visualisierung für das Agenten-Lauffenster & Projekt-Charts (<projekt>/charts/)
# ═══════════════════════════════════════════════════════════════════════════

def _save_fig_atomic(fig, out_path: str, dpi: int = 140) -> str:
    """Speichert eine Matplotlib-Figur atomar als PNG, damit Watcher nie halbe Dateien lesen."""
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    tmp = f"{out_path}.tmp.{os.getpid()}.png"
    try:
        fig.savefig(tmp, dpi=dpi, bbox_inches="tight", facecolor=fig.get_facecolor())
        os.replace(tmp, out_path)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
    return out_path


def _wire_color_width(net: str, raw_w: float = 0.5) -> tuple[str, float]:
    n = (net or "").upper()
    if n in ("HV_BUS", "HV_IN", "HV_FUSED") or n.startswith("HV_"):
        if "GND" in n:
            return "#1d4ed8", 2.2
        return "#dc2626", 2.4
    if n.startswith(("PHASE_", "MOTOR_")):
        return "#ea580c", 2.3
    if n.startswith(("PWM_", "DRV_", "GATE_")):
        return "#7c3aed", 1.35
    if n.startswith(("CAN_", "RES_", "ADC_")) or n in ("+3V3", "LV_GND"):
        return "#0f766e", 1.25
    return "#475569", max(1.0, min(2.2, float(raw_w or 0.5) * 1.1))


def render_arrangement_png(design: dict[str, Any], out_path: str) -> str:
    """Rendert die 3-Platinen-Anordnung (Rohr um Motor / Linear / Stapel) + Eckdaten als PNG."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Circle, FancyBboxPatch, Polygon

    specs = design.get("motor_specs") or {}
    cls = design.get("inverter_class") or {}
    arr = design.get("arrangement") or {}
    boards = arr.get("boards") or []
    mode = arr.get("layout_mode") or "tube_radial"
    tube = arr.get("tube") or {}
    od = float(tube.get("od_mm") or specs.get("statorOD_mm") or 200.0)
    shaft_d = float(specs.get("shaftD_mm") or od * 0.22)
    gap = float(tube.get("air_gap_mm") or 6.0)
    axial_len = float(tube.get("length_mm") or specs.get("axialLen_mm") or 120.0)

    board_colors = {"P1": "#d97706", "P2": "#059669", "P3": "#4f46e5"}
    board_fills  = {"P1": "#fef3c7", "P2": "#d1fae5", "P3": "#e0e7ff"}

    fig, (ax1, ax2) = plt.subplots(
        1, 2, figsize=(11.2, 5.2), dpi=140,
        gridspec_kw={"width_ratios": [1.15, 1.0]},
    )
    fig.patch.set_facecolor("#ffffff")

    # ── Links: Querschnitt / Platinen-Anordnung ─────────────────────────────
    ax1.set_facecolor("#f8fafc")
    ax1.set_aspect("equal", adjustable="box")
    ax1.grid(True, linestyle=":", color="#cbd5e1", linewidth=0.7, zorder=0)

    if mode == "tube_radial":
        r_stat = od / 2.0
        r_gap = r_stat + gap
        ax1.add_patch(Circle((0, 0), r_stat, facecolor="#cbd5e1", edgecolor="#334155", lw=1.6, zorder=2))
        ax1.add_patch(Circle((0, 0), r_stat * 0.68, facecolor="#e2e8f0", edgecolor="#64748b", lw=1.0, ls="--", zorder=3))
        ax1.add_patch(Circle((0, 0), max(6.0, shaft_d / 2.0), facecolor="#94a3b8", edgecolor="#1e293b", lw=1.2, zorder=4))
        ax1.add_patch(Circle((0, 0), r_gap, facecolor="none", edgecolor="#0284c7", lw=1.1, ls="--", zorder=3))
        ax1.text(0, 0, f"Stator\nØ{od:.0f} mm", ha="center", va="center",
                 fontsize=8.5, fontweight="bold", color="#0f172a", zorder=6)

        pcb_t = max(4.0, od * 0.032)
        max_ext = r_gap + pcb_t + 35.0
        for b in boards:
            name = b.get("name", "P?")
            w_mm = float(b.get("width_mm") or 70.0)
            ang = math.radians(float(b.get("angle_deg") or 0.0))
            ux, uy = math.cos(ang), math.sin(ang)
            tx, ty = -uy, ux  # Tangentialvektor
            # Rechteck tangential am Radius r_gap
            r0 = r_gap + 1.5
            r1 = r0 + pcb_t
            hw = w_mm / 2.0
            pts = [
                (r0 * ux - hw * tx, r0 * uy - hw * ty),
                (r0 * ux + hw * tx, r0 * uy + hw * ty),
                (r1 * ux + hw * tx, r1 * uy + hw * ty),
                (r1 * ux - hw * tx, r1 * uy - hw * ty),
            ]
            col = board_colors.get(name, "#334155")
            fill = board_fills.get(name, "#f1f5f9")
            ax1.add_patch(Polygon(pts, closed=True, facecolor=fill, edgecolor=col, lw=2.0, zorder=5))
            lx, ly = (r1 + 32.0) * ux, (r1 + 32.0) * uy
            ax1.text(lx, ly, f"{name} ({w_mm:.0f}×{float(b.get('length_mm') or axial_len):.0f} mm)\n{int(b.get('angle_deg') or 0)}°",
                     ha="center", va="center", fontsize=8, fontweight="bold", color=col,
                     bbox={"boxstyle": "round,pad=0.25", "facecolor": "#ffffff", "edgecolor": col, "alpha": 0.94},
                     zorder=7)
            max_ext = max(max_ext, abs(lx) + 52.0, abs(ly) + 34.0)
        ax1.set_xlim(-max_ext, max_ext)
        ax1.set_ylim(-max_ext, max_ext)
        ax1.set_title(f"Rohranordnung um Stator (Spalt {gap:.0f} mm)", fontsize=10, fontweight="bold", color="#0f172a")
    elif mode == "linear":
        x_cur = 0.0
        max_h = 0.0
        for idx, b in enumerate(boards):
            name = b.get("name", f"P{idx+1}")
            bl = float(b.get("length_mm") or 120.0)
            bw = float(b.get("width_mm") or 80.0)
            col = board_colors.get(name, "#334155")
            fill = board_fills.get(name, "#f1f5f9")
            ax1.add_patch(FancyBboxPatch((x_cur, 0), bl, bw, boxstyle="round,pad=2",
                                         facecolor=fill, edgecolor=col, lw=2.0, zorder=4))
            ax1.text(x_cur + bl / 2, bw / 2, f"{name}\n{bl:.0f}×{bw:.0f} mm",
                     ha="center", va="center", fontsize=8.5, fontweight="bold", color=col, zorder=5)
            if idx < len(boards) - 1:
                ax1.plot([x_cur + bl, x_cur + bl + 12.0], [bw * 0.35, bw * 0.35], color="#475569", lw=2.5, zorder=3)
                ax1.plot([x_cur + bl, x_cur + bl + 12.0], [bw * 0.65, bw * 0.65], color="#475569", lw=2.5, zorder=3)
            x_cur += bl + 12.0
            max_h = max(max_h, bw)
        ax1.set_xlim(-15, x_cur + 10)
        ax1.set_ylim(-20, max_h + 25)
        ax1.set_title("Lineare Gehäuse-Anordnung (3 Platinen)", fontsize=10, fontweight="bold", color="#0f172a")
    else:  # stack
        max_l = max((float(b.get("length_mm") or 120.0) for b in boards), default=120.0)
        for idx, b in enumerate(boards):
            name = b.get("name", f"P{idx+1}")
            bl = float(b.get("length_mm") or 120.0)
            y0 = idx * 28.0
            col = board_colors.get(name, "#334155")
            fill = board_fills.get(name, "#f1f5f9")
            ax1.add_patch(FancyBboxPatch((0, y0), bl, 10.0, boxstyle="round,pad=1",
                                         facecolor=fill, edgecolor=col, lw=2.0, zorder=4))
            ax1.text(bl / 2, y0 + 5.0, f"{name}: {b.get('role', '')} ({bl:.0f} mm)",
                     ha="center", va="center", fontsize=8, fontweight="bold", color=col, zorder=5)
        ax1.set_xlim(-15, max_l + 15)
        ax1.set_ylim(-15, len(boards) * 28.0 + 18)
        ax1.set_title("Stapel-Anordnung (Seitenansicht, Z = 25 mm)", fontsize=10, fontweight="bold", color="#0f172a")
    ax1.set_xlabel("mm", fontsize=8.5, color="#475569")
    ax1.set_ylabel("mm", fontsize=8.5, color="#475569")
    ax1.tick_params(labelsize=8, colors="#475569")

    # ── Rechts: Elektrische & Mechanische Eckdaten ──────────────────────────
    ax2.axis("off")
    v_dc = float(specs.get("v_dc_V") or 400.0)
    i_max = float(specs.get("i_max_A") or 400.0)
    f_el = float(specs.get("f_el_Hz") or 0.0)
    f_sw = max(float(cls.get("f_sw_kHz") or 16.0), round(max(10.0, f_el * 15.0 / 1000.0), 1))
    rows = [
        ("Projekt / Motor", f"{design.get('project_name', '')} ({specs.get('project_id', '')})"),
        ("Spannungsklasse", f"{cls.get('klasse', '–')} · {v_dc:.0f} V DC / {i_max:.0f} A"),
        ("Leistung / Module", f"{specs.get('k_module', 1)}× {specs.get('S_modul_kVA', '–')} kVA ({specs.get('topologie', '–')})"),
        ("Frequenzen", f"f_el = {f_el:.0f} Hz @ {float(specs.get('rpm_max') or 0):.0f} 1/min · f_sw = {f_sw:.1f} kHz"),
        ("Halbleiter", str(cls.get("fet") or "–")),
        ("Gate-Treiber", str(cls.get("drv") or "–")),
        ("Isolation IEC 60664-1", f"Luft-/Kriechstrecke ≥ {cls.get('clearance_mm', '–')} mm"),
        ("Kühlung / Bauraum", f"{specs.get('cooling', '–')} · Ø{od:.0f}×{axial_len:.0f} mm"),
        ("Verbinder", str(arr.get("connector_type") or "–")),
    ]
    ax2.text(0.0, 0.98, "Leistungselektronik — 3-Platinen-Konzept (B6)",
             fontsize=11, fontweight="bold", color="#0f172a", va="top", transform=ax2.transAxes)
    y = 0.89
    for k, v in rows:
        ax2.text(0.0, y, k + ":", fontsize=8.3, fontweight="bold", color="#475569", va="top", transform=ax2.transAxes)
        ax2.text(0.36, y, v, fontsize=8.3, color="#0f172a", va="top", transform=ax2.transAxes)
        y -= 0.072

    y -= 0.03
    ax2.text(0.0, y, "Aufteilung der 3 Platinen:", fontsize=8.8, fontweight="bold", color="#0f172a",
             va="top", transform=ax2.transAxes)
    y -= 0.06
    for b in boards:
        name = b.get("name", "P?")
        col = board_colors.get(name, "#334155")
        ax2.text(0.02, y, f"■ {name}", fontsize=8.5, fontweight="bold", color=col, va="top", transform=ax2.transAxes)
        ax2.text(0.14, y, f"{b.get('role', '')} ({float(b.get('length_mm') or 0):.0f}×{float(b.get('width_mm') or 0):.0f} mm)",
                 fontsize=8.2, color="#1e293b", va="top", transform=ax2.transAxes)
        y -= 0.068

    fig.suptitle(
        f"Schritt 1/3 · Mechanische Platinen-Anordnung — {design.get('project_name', '')}",
        fontsize=11.5, fontweight="bold", color="#0f172a", y=0.99,
    )
    fig.tight_layout(rect=[0, 0, 1, 0.95])
    try:
        return _save_fig_atomic(fig, out_path, dpi=140)
    finally:
        plt.close(fig)


def render_schematic_png(design: dict[str, Any], out_path: str, *, beautified: bool = False) -> str:
    """Rendert den 3-Phasen-B6-Schaltplan (Bauteile, H/V-Leitungen, Knoten, Platinen-Zonen) als PNG."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Circle, FancyBboxPatch

    comps = design.get("components") or []
    wires = design.get("wires") or []
    juncs = design.get("junctions") or []
    specs = design.get("motor_specs") or {}
    cls = design.get("inverter_class") or {}

    fig, ax = plt.subplots(figsize=(13.5, 7.6), dpi=140)
    fig.patch.set_facecolor("#ffffff")
    ax.set_facecolor("#f8fafc")

    # Platinen-Farben für saubere Bauteil-Badges (keine überlappenden Zonen nach H/V-Beautify)
    board_badge = {
        "P1": ("#d97706", "#fef3c7"),
        "P2": ("#059669", "#d1fae5"),
        "P3": ("#4f46e5", "#e0e7ff"),
    }

    # Leitungen (H/V-geroutet, nach Netzklasse farbcodiert)
    for w in wires:
        col, lw = _wire_color_width(w.get("net") or "", w.get("width") or 0.5)
        ax.plot([float(w.get("x1") or 0), float(w.get("x2") or 0)],
                [float(w.get("y1") or 0), float(w.get("y2") or 0)],
                color=col, lw=lw, solid_capstyle="round", alpha=0.88, zorder=3)

    # Knotenpunkte (Junctions)
    for j in juncs:
        col, _ = _wire_color_width(j.get("net") or "")
        ax.add_patch(Circle((float(j.get("x") or 0), float(j.get("y") or 0)),
                            radius=4.5, facecolor=col, edgecolor="#ffffff", lw=0.7, zorder=4))

    # Bauteile als saubere Schaltsymbole / Blöcke
    type_size = {
        "MCU": (110, 220, "#dbeafe", "#1d4ed8"),
        "DRV": (106, 62, "#ede9fe", "#6d28d9"),
        "ISO": (106, 56, "#e0f2fe", "#0369a1"),
        "DCDC": (106, 56, "#ffedd5", "#c2410c"),
        "CURR": (104, 54, "#ccfbf1", "#0f766e"),
        "MOSFET": (66, 68, "#fee2e2", "#b91c1c"),
        "HV_CONN": (70, 56, "#fecaca", "#991b1b"),
        "CONN": (72, 72, "#e2e8f0", "#334155"),
        "BUS": (72, 72, "#e0e7ff", "#3730a3"),
        "PWR": (48, 30, "#fef2f2", "#dc2626"),
        "GND": (48, 30, "#eff6ff", "#1d4ed8"),
        "FUSE": (64, 30, "#fef9c3", "#a16207"),
        "SHUNT": (64, 30, "#fef3c7", "#b45309"),
        "TEMP": (64, 30, "#f0fdf4", "#15803d"),
        "R": (58, 24, "#f8fafc", "#334155"),
        "C": (54, 28, "#f8fafc", "#334155"),
    }
    all_x, all_y = [], []
    for c in comps:
        cx, cy = float(c.get("x") or 0), float(c.get("y") or 0)
        ctype = str(c.get("type") or "")
        bw, bh, fill, edge = type_size.get(ctype, (64, 36, "#f8fafc", "#334155"))
        if ctype == "MCU":
            pins = int(c.get("pin_count") or 16)
            bh = max(90, (pins // 2) * 18 + 20)
        ax.add_patch(FancyBboxPatch(
            (cx - bw / 2, cy - bh / 2), bw, bh,
            boxstyle="round,pad=2", facecolor=fill, edgecolor=edge, lw=1.4, zorder=5,
        ))
        ref = str(c.get("ref") or "")
        val = str(c.get("val") or "")
        if len(val) > 22:
            val = val[:20] + "…"
        ax.text(cx, cy - (4 if bh >= 40 else 2), ref, ha="center", va="center",
                fontsize=7.6, fontweight="bold", color="#0f172a", zorder=6)
        if val:
            ax.text(cx, cy + (10 if bh >= 40 else 8), val, ha="center", va="center",
                    fontsize=6.3, color="#334155", zorder=6)
        b_tag = str(c.get("board") or "")
        if b_tag in board_badge:
            bcol, bfill = board_badge[b_tag]
            ax.text(cx + bw / 2 - 2, cy - bh / 2 + 2, b_tag, ha="right", va="top",
                    fontsize=5.6, fontweight="bold", color=bcol,
                    bbox={"boxstyle": "round,pad=0.14", "facecolor": bfill, "edgecolor": bcol, "lw": 0.6},
                    zorder=7)
        all_x.extend([cx - bw / 2 - 90, cx + bw / 2 + 90])
        all_y.extend([cy - bh / 2 - 80, cy + bh / 2 + 80])

    for w in wires:
        all_x.extend([float(w.get("x1") or 0), float(w.get("x2") or 0)])
        all_y.extend([float(w.get("y1") or 0), float(w.get("y2") or 0)])

    ax.set_aspect("equal", adjustable="box")
    if all_x and all_y:
        ax.set_xlim(min(all_x), max(all_x))
        ax.set_ylim(max(all_y), min(all_y))  # Y nach unten wie im Platinendesigner!
    ax.grid(True, linestyle=":", color="#cbd5e1", linewidth=0.5, zorder=0)
    ax.tick_params(labelsize=7, colors="#94a3b8")

    # Farblegende unten
    legend_items = [
        ("#dc2626", "HV-Bus (+)"),
        ("#1d4ed8", "HV-Masse (−)"),
        ("#ea580c", "3-Phasen U/V/W"),
        ("#7c3aed", "PWM / Gate-Treiber"),
        ("#0f766e", "CAN-FD / Resolver / Logik"),
    ]
    handles = [plt.Line2D([0], [0], color=col, lw=2.5, label=lbl) for col, lbl in legend_items]
    ax.legend(handles=handles, loc="lower center", bbox_to_anchor=(0.5, -0.07),
              ncol=5, frameon=True, facecolor="#ffffff", edgecolor="#cbd5e1", fontsize=8)

    opt_tag = "H/V-optimiert" if beautified else "Roh-Verlegung"
    v_dc = float(specs.get("v_dc_V") or 400.0)
    i_max = float(specs.get("i_max_A") or 400.0)
    ax.set_title(
        f"Schritt 2/3 · Schaltplan {design.get('project_name', '')} ({cls.get('klasse', '')}, "
        f"{v_dc:.0f} V / {i_max:.0f} A) — {len(comps)} Bauteile · {len(wires)} Leitungen · "
        f"{len(juncs)} Knoten ({opt_tag})",
        fontsize=10.5, fontweight="bold", color="#0f172a", pad=10,
    )
    fig.tight_layout()
    try:
        return _save_fig_atomic(fig, out_path, dpi=140)
    finally:
        plt.close(fig)


def render_pcb_png(pcb_res: dict[str, Any], design: dict[str, Any], out_path: str) -> str:
    """Rendert das optimierte PCB-Placement (HV/LV-Zonen, Footprints, Ratsnest, Abstände) als PNG."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Circle, FancyBboxPatch, Rectangle

    bw = float(pcb_res.get("board_w_mm") or 120.0)
    bh = float(pcb_res.get("board_h_mm") or 80.0)
    items = pcb_res.get("items") or []
    holes = pcb_res.get("holes") or []
    ratsnest = pcb_res.get("ratsnest") or []
    metrics = pcb_res.get("metrics") or {}

    fig, ax = plt.subplots(figsize=(11.0, 6.2), dpi=140)
    fig.patch.set_facecolor("#ffffff")
    ax.set_facecolor("#0b1220")

    # Platinen-Umriss (FR-4 Dunkelgrün)
    ax.add_patch(FancyBboxPatch(
        (0, 0), bw, bh, boxstyle="round,pad=0.6",
        facecolor="#123828", edgecolor="#4ade80", lw=2.0, zorder=1,
    ))

    # Befestigungsbohrungen
    for h in holes:
        hx = float(h.get("x_mm") if isinstance(h, dict) else h[0])
        hy = float(h.get("y_mm") if isinstance(h, dict) else h[1])
        ax.add_patch(Circle((hx, hy), 2.1, facecolor="#0b1220", edgecolor="#eab308", lw=1.2, zorder=2))

    # Ratsnest (Luftlinien)
    for seg in ratsnest[:400]:
        if isinstance(seg, dict):
            x1, y1 = float(seg.get("x1", seg.get("x1_mm", 0))), float(seg.get("y1", seg.get("y1_mm", 0)))
            x2, y2 = float(seg.get("x2", seg.get("x2_mm", 0))), float(seg.get("y2", seg.get("y2_mm", 0)))
        elif isinstance(seg, (list, tuple)) and len(seg) >= 4:
            x1, y1, x2, y2 = float(seg[0]), float(seg[1]), float(seg[2]), float(seg[3])
        else:
            continue
        ax.plot([x1, x2], [y1, y2], color="#38bdf8", lw=0.6, alpha=0.45, zorder=3)

    # HV/LV-Footprints
    dom_colors = {
        "HV_POWER": ("#7f1d1d", "#f87171"),
        "HV": ("#7f1d1d", "#f87171"),
        "GATE_DRV": ("#4c1d95", "#c084fc"),
        "ISO": ("#1e3a8a", "#60a5fa"),
        "LV_CTRL": ("#14532d", "#4ade80"),
        "LV": ("#14532d", "#4ade80"),
    }
    hv_xs, lv_xs = [], []
    for it in items:
        cx, cy = float(it.get("x_mm") or 0), float(it.get("y_mm") or 0)
        bb = it.get("bbox")
        if isinstance(bb, (list, tuple)) and len(bb) == 4:
            x0, y0, x1, y1 = [float(v) for v in bb]
            w, h = max(3.0, abs(x1 - x0)), max(3.0, abs(y1 - y0))
            # Prüfen ob bbox absolut oder relativ zum Zentrum ist
            rx = x0 if (x0 >= -5 and x1 <= bw + 5 and (x0 <= cx <= x1)) else (cx - w / 2)
            ry = y0 if (y0 >= -5 and y1 <= bh + 5 and (y0 <= cy <= y1)) else (cy - h / 2)
        else:
            w, h = 8.0, 6.0
            rx, ry = cx - w / 2, cy - h / 2
        is_hv = bool(it.get("is_hv"))
        ctype = str(it.get("type") or "").upper()
        if ctype == "DRV":
            fill, edge = "#4c1d95", "#c084fc"
        elif ctype in ("ISO", "DCDC"):
            fill, edge = "#1e3a8a", "#60a5fa"
        elif is_hv or ctype in ("MOSFET", "HV_CONN", "FUSE", "SHUNT"):
            fill, edge = "#7f1d1d", "#f87171"
        elif ctype in ("MCU", "BUS", "CONN", "CURR", "TEMP"):
            fill, edge = "#14532d", "#4ade80"
        else:
            fill, edge = "#1e293b", "#94a3b8"
        ax.add_patch(Rectangle((rx, ry), w, h, facecolor=fill, edgecolor=edge, lw=1.2, alpha=0.92, zorder=4))
        ax.text(rx + w / 2, ry + h / 2, str(it.get("ref") or ""),
                ha="center", va="center", fontsize=6.6, fontweight="bold", color="#f8fafc", zorder=5)
        if is_hv:
            hv_xs.append(rx + w)
            hv_xs.append(rx)
        else:
            lv_xs.append(rx)

    # HV/LV-Isolationszone kennzeichnen, wenn trennbar
    gap_mm = metrics.get("min_hv_lv_gap_mm")
    tgt_mm = metrics.get("hv_target_mm")
    gap_txt = f"HV/LV-Abstand: {gap_mm:.2f} mm (Soll ≥ {tgt_mm} mm)" if gap_mm is not None else f"Soll ≥ {tgt_mm} mm"
    rn_b = metrics.get("ratsnest_before_mm")
    rn_a = metrics.get("ratsnest_after_mm")
    rn_txt = f" · Ratsnest: {rn_b:.0f} → {rn_a:.0f} mm" if (rn_b is not None and rn_a is not None) else ""

    ax.set_xlim(-6, bw + 6)
    ax.set_ylim(bh + 6, -6)
    ax.set_aspect("equal", adjustable="box")
    ax.set_xlabel("X [mm]", color="#334155", fontsize=8.5)
    ax.set_ylabel("Y [mm]", color="#334155", fontsize=8.5)
    ax.tick_params(colors="#475569", labelsize=8)
    ax.set_title(
        f"Schritt 3/3 · PCB-Placement {design.get('project_name', '')} "
        f"({bw:.0f}×{bh:.0f} mm, {len(items)} Footprints) — {gap_txt}{rn_txt}",
        fontsize=10.2, fontweight="bold", color="#0f172a", pad=10,
    )
    handles = [
        plt.Rectangle((0, 0), 1, 1, facecolor="#7f1d1d", edgecolor="#f87171", label="HV-Leistung"),
        plt.Rectangle((0, 0), 1, 1, facecolor="#4c1d95", edgecolor="#c084fc", label="Gate-Treiber"),
        plt.Rectangle((0, 0), 1, 1, facecolor="#1e3a8a", edgecolor="#60a5fa", label="Galv. Isolation"),
        plt.Rectangle((0, 0), 1, 1, facecolor="#14532d", edgecolor="#4ade80", label="LV-Controller"),
    ]
    ax.legend(handles=handles, loc="lower center", bbox_to_anchor=(0.5, -0.14),
              ncol=4, frameon=True, facecolor="#ffffff", edgecolor="#cbd5e1", fontsize=8)
    fig.tight_layout()
    try:
        return _save_fig_atomic(fig, out_path, dpi=140)
    finally:
        plt.close(fig)


def execute_inverter_build(
    project_dir: str,
    project_id: str,
    *,
    sketch_port: int = 8765,
    layout_mode: str = "tube_radial",
    project_name: str | None = None,
    beautify: bool = True,
    optimize_pcb: bool = True,
    render_charts: bool = True,
    step_delay_s: float = 0.0,
) -> dict[str, Any]:
    """Führt den kompletten Bau der 3-Phasen-B6-Leistungselektronik gegen den
    laufenden ``platine-designer`` aus und rendert Live-Bilder nach ``<projekt>/charts/``.

    Einziger Ausfuehrungspfad fuer Browser-Button (``/sketch_bridge/build_inverter``)
    UND Agenten-CLI (``cae_cli.py platine``), damit beide identische Ergebnisse liefern.
    """
    import time
    import urllib.request

    pkg = build_inverter_project(
        project_dir, project_id,
        layout_mode=layout_mode,
        project_name=project_name,
    )
    base_url = f"http://127.0.0.1:{int(sketch_port)}"
    charts_dir = os.path.join(project_dir, "charts")
    rendered_charts: list[str] = []

    def _post_designer(path: str, payload: dict, timeout: float = 25.0) -> dict:
        req = urllib.request.Request(
            base_url + path,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))

    design = pkg["design"]

    # Schritt 1: Mechanische 3-Platinen-Anordnung rendern (sofort im Agenten-Lauffenster sichtbar!)
    if render_charts:
        try:
            p_arr = os.path.join(charts_dir, "platine_anordnung.png")
            render_arrangement_png(design, p_arr)
            rendered_charts.append("charts/platine_anordnung.png")
            if step_delay_s > 0:
                time.sleep(step_delay_s)
        except Exception:
            pass

    # Schritt 2: V-Modell-Projektkarte im Platinendesigner anlegen
    card_resp = _post_designer("/designer/project_card", pkg["card"], timeout=20.0)

    # Schritt 3: H/V-Schaltplan-Optimierung ("Schön anordnen & neu verbinden")
    beautified = False
    beautify_stats = None
    if beautify:
        try:
            bres = _post_designer("/designer/beautify_schematic", {"design": design}, timeout=25.0)
            bdes = (bres.get("design") if isinstance(bres, dict) else None) or bres
            if isinstance(bres, dict) and bres.get("ok") and isinstance(bdes, dict) and bdes.get("components"):
                design["components"] = bdes["components"]
                design["wires"] = bdes.get("wires", design["wires"])
                design["junctions"] = bdes.get("junctions", [])
                beautify_stats = bres.get("stats")
                beautified = True
        except Exception:
            beautified = False

    # Schritt 4: Fertiges Design im Platinendesigner speichern
    save_resp = _post_designer("/designer/save_project", design, timeout=20.0)
    if not save_resp.get("ok"):
        raise RuntimeError(save_resp.get("error") or "Speichern im Platinendesigner fehlgeschlagen")

    pname = save_resp.get("name") or pkg["project_name"]
    designer_url = f"{base_url}/designer?project={pname}"

    # Schaltplan-Bild ins Projekt rendern
    if render_charts:
        try:
            p_sch = os.path.join(charts_dir, "platine_schaltplan.png")
            render_schematic_png(design, p_sch, beautified=beautified)
            rendered_charts.append("charts/platine_schaltplan.png")
            if step_delay_s > 0:
                time.sleep(step_delay_s)
        except Exception:
            pass

    # Schritt 5: Optional PCB-Placement-Optimierung mit IEC 60664-1 HV/LV-Abstand
    pcb_metrics = None
    if optimize_pcb:
        try:
            hv_gap = float(pkg["inverter_class"].get("clearance_mm") or 4.5)
            pcb_res = _post_designer(
                "/designer/optimize_pcb_layout",
                {"design": design, "hv_clearance_mm": hv_gap},
                timeout=45.0,
            )
            if isinstance(pcb_res, dict) and pcb_res.get("ok"):
                pcb_metrics = pcb_res.get("metrics") or {}
                pcb_metrics["board_w_mm"] = pcb_res.get("board_w_mm")
                pcb_metrics["board_h_mm"] = pcb_res.get("board_h_mm")
                if render_charts:
                    p_pcb = os.path.join(charts_dir, "platine_pcb.png")
                    render_pcb_png(pcb_res, design, p_pcb)
                    rendered_charts.append("charts/platine_pcb.png")
        except Exception:
            pcb_metrics = None

    # Spur in der Motor-Projektakte (project.json)
    try:
        import ema_projekt
        ema_projekt.append_evolution(project_dir, {
            "action": "inverter_ecad",
            "ref": pname,
            "note": (f"Leistungselektronik {pkg['inverter_class']['klasse']} "
                     f"({pkg['specs']['v_dc_V']:.0f} V / {pkg['specs']['i_max_A']:.0f} A, "
                     f"{len(design['components'])} Bauteile, {layout_mode}) im Platinendesigner angelegt"),
        })
    except Exception:
        pass

    return {
        "ok": True,
        "project_name": pname,
        "url": designer_url,
        "layout_mode": layout_mode,
        "beautified": beautified,
        "beautify_stats": beautify_stats,
        "pcb_metrics": pcb_metrics,
        "charts": rendered_charts,
        "n_components": len(design["components"]),
        "n_wires": len(design["wires"]),
        "n_junctions": len(design.get("junctions") or []),
        "specs": pkg["specs"],
        "inverter_class": pkg["inverter_class"],
        "f_sw_kHz": pkg["f_sw_kHz"],
        "graph_url": card_resp.get("graph_url"),
    }
