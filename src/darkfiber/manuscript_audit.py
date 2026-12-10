"""
DarkFiber — automated F2.G2 audit of the manuscript (checklist
`docs/plan_fase2_paper.md` §7-bis).

Verifies a manuscript draft (Markdown) against the frozen series. It never
edits the manuscript and never writes prose: it only reports.

Every expected number is recomputed here from the frozen
`figures/snr_curve_<id>.json` through the already-tested functions of
`series_robustness.py` and `paper_figures.py` -- nothing is typed in by hand,
except the two values the checklist names that no module in the repo
produces (contamination floor and acquisition-configuration difference),
which are marked as REGISTERED with their source.

Matching rule for numbers: a displayed value passes if the expected value
rounds to it at the number of decimals displayed (1.50 matches 1.5,
0.7381 matches 0.738095...). One digit off fails the cell.

Statuses: OK, FALLA (blocks submission), REVISAR (a human must read the
excerpt -- the checklist asks for judgement there, not a string match).

Usage: python -m darkfiber.manuscript_audit docs/manuscript_EN_final_v1.md
       [--out report.md]
Exit code 1 if any check is FALLA.
"""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass
from functools import lru_cache

from ._cli_utf8 import ensure_utf8_stdio
from .paper_figures import DISPLAY_NAMES, observed_proxy_correlations
from .series_robustness import (
    ARRAY_IDS,
    GEOMETRY,
    build_report,
    find_bracket,
    load_curve_json,
)

OK, FAIL, REVIEW = "OK", "FALLA", "REVISAR"

# The five telecom-fibre installations of §4.4 (deployment setting from
# Table 2 / docs/array_geometry_table.md). Ratio and fraction are recomputed
# from the frozen SNR50 values, not copied.
TELECOM_SUBGROUP: tuple[str, ...] = (
    "stanford2_sandhill",
    "ridgecrest_north",
    "fossa",
    "stanford1_campus",
    "arcata",
)

# Values the checklist requires that no module in the repo computes. Source:
# docs/plan_fase2_paper.md §7-bis. Checked for presence only.
REGISTERED = {
    "contamination_floor": ("4.57", "piso de contaminación del pool de ruido, §5"),
    "acquisition_difference": ("0.67", "diferencia mixta vs. configuración única, §6.4"),
}

TABLE4_ROWS = {
    "Channel count": "n_ch",
    "Channel spacing": "dx",
    "Array aperture": "aperture_m",
    "Sampling rate": "fs",
}

N_LIMITATIONS = 13
MIN_REFERENCES = 20


@dataclass
class Check:
    group: str
    name: str
    status: str
    detail: str = ""


# ---------------------------------------------------------------- numbers


def parse_number(text: str) -> float:
    cleaned = text.strip().replace("−", "-").replace(",", "").replace("+", "")
    return float(cleaned)


def decimals(text: str) -> int:
    text = text.strip()
    return len(text.split(".", 1)[1]) if "." in text else 0


def rounds_to(displayed: str, expected: float) -> bool:
    """True if `expected` rounded to the decimals of `displayed` equals it."""
    value = parse_number(displayed)
    tol = 0.5 * 10 ** (-decimals(displayed)) + 1e-12
    return abs(value - expected) <= tol


def fmt(value: float, places: int) -> str:
    return f"{value:,.{places}f}"


@lru_cache(maxsize=1)
def expected_values() -> dict:
    """Everything the manuscript is checked against, from the frozen series."""
    report = build_report()
    point = {row["array_id"]: row["snr50_rederived"] for row in report["arrays"]}
    envelope = {row["array_id"]: tuple(row["envelope"]) for row in report["arrays"]}
    brackets = {}
    for array_id in ARRAY_IDS:
        lo, hi = find_bracket(load_curve_json(array_id)["curve"])
        brackets[array_id] = (lo, hi)
    spread = max(point.values()) / min(point.values())
    telecom = [point[a] for a in TELECOM_SUBGROUP]
    telecom_ratio = max(telecom) / min(telecom)
    return dict(
        point=point,
        envelope=envelope,
        brackets=brackets,
        correlations=observed_proxy_correlations(point),
        critical=report["critical_rho_n8_two_tailed"],
        cota_a=report["cota_a"],
        cota_b=report["cota_b"]["SET_PRE_F11"],
        spread=spread,
        spread_floor=report["spread_bound"]["min_ratio_exact"],
        telecom_ratio=telecom_ratio,
        telecom_fraction=telecom_ratio / spread,
    )


# --------------------------------------------------------------- markdown


def sections(text: str) -> list[tuple[str, str]]:
    """(heading, body) for every ##/### heading, in order."""
    parts = re.split(r"^(#{2,3} .+)$", text, flags=re.MULTILINE)
    out = []
    for i in range(1, len(parts), 2):
        out.append((parts[i].lstrip("#").strip(), parts[i + 1]))
    return out


def section(text: str, prefix: str) -> str | None:
    """Body of the first heading that starts with `prefix` (e.g. '4.3', '5.')."""
    for heading, body in sections(text):
        if heading.startswith(prefix):
            return body
    return None


def table_after(text: str, caption: str) -> list[dict[str, str]] | None:
    """Rows of the first Markdown table after the line starting with
    `**{caption}`, as dicts keyed by header cell."""
    lines = text.splitlines()
    start = next((i for i, ln in enumerate(lines) if ln.startswith(f"**{caption}")), None)
    if start is None:
        return None
    rows: list[list[str]] = []
    for ln in lines[start + 1 :]:
        if ln.startswith("|"):
            cells = [c.strip() for c in ln.strip().strip("|").split("|")]
            if not all(re.fullmatch(r":?-+:?", c) for c in cells):
                rows.append(cells)
        elif rows:
            break
    if not rows:
        return None
    header = rows[0]
    return [dict(zip(header, r, strict=False)) for r in rows[1:]]


def sentences(text: str) -> list[str]:
    flat = re.sub(r"\s+", " ", text)
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+(?=[A-Z*(])", flat) if s.strip()]


def excerpt(text: str, length: int = 220) -> str:
    flat = re.sub(r"\s+", " ", text).strip()
    return flat if len(flat) <= length else flat[:length] + "…"


# ----------------------------------------------------------------- checks


def check_table2(text: str) -> list[Check]:
    group = "Integridad numérica — Tabla 2 (geometría)"
    rows = table_after(text, "Table 2.")
    if rows is None:
        return [Check(group, "Tabla 2", FAIL, "no se encontró la tabla")]
    by_name = {r.get("Installation", ""): r for r in rows}
    cols = {"Channels": "n_ch", "dx (m)": "dx", "Aperture (m)": "aperture_m", "fs (Hz)": "fs"}
    out = []
    for array_id in ARRAY_IDS:
        name = DISPLAY_NAMES[array_id]
        row = by_name.get(name)
        if row is None:
            out.append(Check(group, name, FAIL, "fila ausente"))
            continue
        bad = []
        for col, key in cols.items():
            cell = row.get(col, "")
            try:
                good = rounds_to(cell, GEOMETRY[array_id][key])
            except ValueError:
                good = False
            if not good:
                bad.append(f"{col}: '{cell}' ≠ {GEOMETRY[array_id][key]}")
        out.append(Check(group, name, FAIL if bad else OK, "; ".join(bad)))
    return out


_STEP = re.compile(r"(\d+)/(\d+) at SNR (\d+(?:\.\d+)?)")
_ENV = re.compile(r"\[\s*([\d.]+)\s*,\s*([\d.]+)\s*\]")


def check_table3(text: str) -> list[Check]:
    group = "Integridad numérica — Tabla 3 (SNR50, escalones, envolventes)"
    rows = table_after(text, "Table 3.")
    if rows is None:
        return [Check(group, "Tabla 3", FAIL, "no se encontró la tabla")]
    exp = expected_values()
    by_name = {r.get("Installation", ""): r for r in rows}
    out = []
    for array_id in ARRAY_IDS:
        name = DISPLAY_NAMES[array_id]
        row = by_name.get(name)
        if row is None:
            out.append(Check(group, name, FAIL, "fila ausente"))
            continue
        bad = []
        for col, step in zip(("Lower step", "Upper step"), exp["brackets"][array_id], strict=True):
            m = _STEP.search(row.get(col, ""))
            want = f"{step['hits']}/{step['n']} at SNR {step['snr']:g}"
            if not m or (int(m[1]), int(m[2]), float(m[3])) != (
                step["hits"],
                step["n"],
                step["snr"],
            ):
                bad.append(f"{col}: '{row.get(col, '')}' ≠ '{want}'")
        snr_cell = row.get("SNR50", "")
        if not _safe_rounds(snr_cell, exp["point"][array_id]):
            bad.append(f"SNR50: '{snr_cell}' ≠ {exp['point'][array_id]:.6f}")
        m = _ENV.search(row.get("Propagated envelope", ""))
        lo, hi = exp["envelope"][array_id]
        if not m or not (rounds_to(m[1], lo) and rounds_to(m[2], hi)):
            bad.append(f"envolvente: '{row.get('Propagated envelope', '')}' ≠ [{lo:.4f}, {hi:.4f}]")
        out.append(Check(group, name, FAIL if bad else OK, "; ".join(bad)))
    return out


def _safe_rounds(cell: str, expected: float) -> bool:
    try:
        return rounds_to(cell, expected)
    except ValueError:
        return False


def check_table4(text: str) -> list[Check]:
    group = "Integridad numérica — Tabla 4 (ρ y p exactos)"
    rows = table_after(text, "Table 4.")
    if rows is None:
        return [Check(group, "Tabla 4", FAIL, "no se encontró la tabla")]
    corr = expected_values()["correlations"]
    by_name = {r.get("Parameter", ""): r for r in rows}
    out = []
    for label, proxy in TABLE4_ROWS.items():
        row = by_name.get(label)
        if row is None:
            out.append(Check(group, label, FAIL, "fila ausente"))
            continue
        rho_cell, p_cell = row.get("Spearman ρ", ""), row.get("p (exact)", "")
        bad = []
        if not _safe_rounds(rho_cell, corr[proxy]["rho"]):
            bad.append(f"ρ: '{rho_cell}' ≠ {corr[proxy]['rho']:+.6f}")
        if not _safe_rounds(p_cell, corr[proxy]["p_exact"]):
            bad.append(f"p: '{p_cell}' ≠ {corr[proxy]['p_exact']:.6f}")
        out.append(Check(group, label, FAIL if bad else OK, "; ".join(bad)))
    return out


def _presence(group: str, name: str, body: str | None, wanted: str, where: str) -> Check:
    if body is None:
        return Check(group, name, FAIL, f"no se encontró la sección {where}")
    if re.search(rf"(?<![\d.]){re.escape(wanted)}(?![\d])", body):
        return Check(group, name, OK, f"'{wanted}' en {where}")
    return Check(group, name, FAIL, f"no aparece '{wanted}' en {where}")


def check_inline_numbers(text: str) -> list[Check]:
    group = "Integridad numérica — cifras en el texto"
    e = expected_values()
    crit = e["critical"]
    s41, s43, s44, s46 = (section(text, p) for p in ("4.1", "4.3", "4.4", "4.6"))
    abstract = section(text, "Abstract")
    items = [
        ("Umbral crítico ρ", s43, fmt(crit["critical_rho"], 4), "§4.3"),
        ("p en el umbral", s43, fmt(crit["critical_p"], 5), "§4.3"),
        ("ρ siguiente (rechazado)", s43, fmt(crit["first_rejected_rho"], 4), "§4.3"),
        ("p siguiente", s43, fmt(crit["first_rejected_p"], 5), "§4.3"),
        ("Permutaciones totales", s43, fmt(crit["total_permutations"], 0), "§4.3"),
        ("Cota A: ordenamientos", s43, fmt(e["cota_a"]["n_orderings_feasible"], 0), "§4.3"),
        ("Cota A: máx |ρ|", s43, fmt(max(e["cota_a"]["max_abs_rho"].values()), 4), "§4.3"),
        ("Cota B: ordenamientos", s46, fmt(e["cota_b"]["n_orderings_feasible"], 0), "§4.6"),
        ("Cota B: máx |ρ|", s46, fmt(max(e["cota_b"]["max_abs_rho"].values()), 4), "§4.6"),
        ("Spread 5.33 (resumen)", abstract, fmt(e["spread"], 2), "Abstract"),
        ("Piso del spread (resumen)", abstract, fmt(e["spread_floor"], 2), "Abstract"),
        ("Spread (§4.1)", s41, fmt(e["spread"], 2), "§4.1"),
        ("Piso del spread (§4.1)", s41, fmt(e["spread_floor"], 2), "§4.1"),
        ("Subgrupo telecom: cociente", s44, fmt(e["telecom_ratio"], 2), "§4.4"),
        ("Subgrupo telecom: fracción", s44, fmt(100 * e["telecom_fraction"], 1) + "%", "§4.4"),
    ]
    out = [_presence(group, n, body, w, where) for n, body, w, where in items]
    for value, label in REGISTERED.values():
        check = _presence(group, label, text, value, "el manuscrito")
        check.detail += " — valor REGISTRADO (no recalculado), fuente: plan §7-bis"
        out.append(check)
    return out


def check_presence(text: str) -> list[Check]:
    group = "Presencia obligatoria"
    out = []

    lim = section(text, "5.")
    if lim is None:
        out.append(Check(group, "Trece limitaciones", FAIL, "no se encontró §5"))
    else:
        numbers = [int(m) for m in re.findall(r"^(\d+)\. ", lim, flags=re.MULTILINE)]
        ok = numbers == list(range(1, N_LIMITATIONS + 1))
        out.append(
            Check(
                group,
                "Trece limitaciones",
                OK if ok else FAIL,
                f"numeradas: {numbers}" if not ok else "1–13, ninguna omitida",
            )
        )

    intro = section(text, "1.") or ""
    no_claim = [
        s
        for s in sentences(intro)
        if re.search(r"not claimed|cited, not claimed|is not the detection method", s, re.I)
    ]
    mentions = all(w in intro.lower() for w in ("slant-stack", "semblance"))
    out.append(
        Check(
            group,
            "Párrafo de no-reclamo (§1)",
            OK if (no_claim and mentions) else FAIL,
            excerpt(" ".join(no_claim)) if no_claim else "no se encontró",
        )
    )

    s32 = section(text, "3.2")
    if s32 is None:
        out.append(Check(group, "Comparabilidad (§3.2)", FAIL, "no se encontró §3.2"))
    else:
        half1 = re.search(r"comparable across installations", s32, re.I)
        half2 = re.search(r"not convertible to absolute", s32, re.I)
        missing = [n for n, h in (("comparable", half1), ("no convertible", half2)) if not h]
        out.append(
            Check(
                group,
                "Comparabilidad (§3.2), dos mitades",
                FAIL if missing else OK,
                f"falta la mitad: {', '.join(missing)}" if missing else "ambas mitades presentes",
            )
        )

    s2 = section(text, "2.")
    has_table = s2 is not None and re.search(r"^\|", s2, flags=re.MULTILINE)
    out.append(Check(group, "Tabla de posicionamiento (§2)", OK if has_table else FAIL, ""))

    notes = text.split("**Notes to Table 2.**", 1)
    found = (
        [x for x in "abcd" if re.search(rf"^\({x}\) ", notes[1], flags=re.MULTILINE)]
        if len(notes) == 2
        else []
    )
    out.append(
        Check(
            group,
            "Cuatro notas de la Tabla 2",
            OK if found == list("abcd") else FAIL,
            f"encontradas: {found}",
        )
    )

    out.append(
        Check(
            group,
            "Serie verificable a mano",
            OK if re.search(r"verified by hand", text, re.I) else FAIL,
            "",
        )
    )
    return out


def check_risk_paragraphs(text: str) -> list[Check]:
    group = "Riesgos de redacción (leer)"
    out = []
    s46 = section(text, "4.6") or ""
    i_value = s46.find("0.9698")
    i_explain = min(
        (i for i in (s46.find("re-run"), s46.find("re-measured")) if i >= 0), default=-1
    )
    order_ok = i_value > i_explain >= 0
    para = next((p for p in s46.split("\n\n") if "0.9698" in p), "")
    closing = sentences(para)[-1] if para else ""
    measured = re.search(r"measur", closing, re.I)
    detail = (
        f"orden {'OK' if order_ok else 'MAL: 0.9698 antes de explicar qué se hizo'}; "
        f"cierre: «{excerpt(closing, 160)}»"
        + ("" if measured else " — no dice que el contrafáctico se eliminó midiendo")
    )
    out.append(Check(group, "§4.6 Cota B", REVIEW if order_ok else FAIL, detail))

    s62 = section(text, "6.2") or ""
    distinct = re.search(r"not the same|must not be conflated", s62, re.I)
    out.append(
        Check(
            group,
            "§6.2 ambiente vs. acoplamiento",
            REVIEW if distinct else FAIL,
            "distinción explícita encontrada" if distinct else "no se encontró la distinción",
        )
    )

    s64 = section(text, "6.4") or ""
    strong = re.search(r"strong evidence|clearly shows|demonstrates", s64, re.I)
    weak = re.search(r"weak", s64, re.I) and "0.67" in s64
    out.append(
        Check(
            group,
            "§6.4 veta de adquisición",
            FAIL if strong else REVIEW,
            "insinúa evidencia fuerte"
            if strong
            else ("declara evidencia débil, 0.67" if weak else "leer"),
        )
    )
    return out


def check_absences(text: str) -> list[Check]:
    group = "Ausencia obligatoria"
    out = []
    novelty = [
        s
        for s in sentences(text)
        if re.search(r"slant-stack|semblance|Theil-Sen|STA/LTA", s, re.I)
        and re.search(r"\bnovel\b|we propose|we introduce|\bfirst\b|new method", s, re.I)
    ]
    out.append(
        Check(
            group,
            "Sin reclamo de novedad sobre el método",
            FAIL if novelty else OK,
            " | ".join(excerpt(s, 160) for s in novelty),
        )
    )
    loose = [
        s
        for s in sentences(text)
        if re.search(r"sensitiv", s, re.I)
        and not re.search(r"\bnot\b|\bno\b|rather than|cannot|instead|invariant", s, re.I)
    ]
    out.append(
        Check(
            group,
            "SNR50 nunca como sensibilidad absoluta",
            REVIEW if loose else OK,
            " | ".join(excerpt(s, 160) for s in loose),
        )
    )
    return out


_PLACEHOLDER = re.compile(r"\[[A-ZÁÉÍÓÚÑ][A-ZÁÉÍÓÚÑ0-9 +:,\-]{3,}[^\]]*\]")
_CITATION = re.compile(
    r"([A-Z][A-Za-zÀ-ÿ\-]+)(?: et al\.| and [A-Z][A-Za-zÀ-ÿ\-]+)?,? \(?(\d{4})\)?"
)


def check_completeness(text: str) -> list[Check]:
    group = "Corchetes y bibliografía"
    out = []
    for m in _PLACEHOLDER.finditer(text):
        line = text.count("\n", 0, m.start()) + 1
        out.append(Check(group, f"Corchete abierto (línea {line})", FAIL, m.group(0)))

    refs_body = section(text, "References") or ""
    entries = [
        p.strip()
        for p in refs_body.split("\n\n")
        if p.strip() and not p.strip().startswith(("*[", "["))
    ]
    out.append(
        Check(
            group,
            f"Bibliografía ≥ {MIN_REFERENCES}",
            OK if len(entries) >= MIN_REFERENCES else FAIL,
            f"{len(entries)} referencias",
        )
    )

    # Table cells are labels (e.g. "CQI 2025"), not citations: scan prose only.
    body = "\n".join(
        ln for ln in text.split("## References", 1)[0].splitlines() if not ln.startswith("|")
    )
    ref_keys = {
        (e.split(",", 1)[0].strip(), y) for e in entries for y in re.findall(r"\((\d{4})\)", e)[:1]
    }
    missing = sorted(
        {
            f"{a} {y}"
            for a, y in _CITATION.findall(body)
            if a not in {"Table", "Figure", "Section", "Limitation", "SNR", "Note"}
            and (a, y) not in ref_keys
        }
    )
    out.append(
        Check(
            group,
            "Citas del texto con su referencia",
            FAIL if missing else OK,
            ("sin entrada en References: " + ", ".join(missing)) if missing else "",
        )
    )
    return out


def check_paragraph_endings(text: str) -> list[Check]:
    group = "Redacción mecánica"
    body = text.split("## References", 1)[0]
    bad = []
    paras = body.split("\n\n")
    for i, para in enumerate(paras):
        p = para.strip()
        if not p or p.startswith(("#", "|", "---", ">", "**Keywords")) or para.startswith("    "):
            continue
        # A sentence that introduces a displayed formula (indented block) ends there.
        if i + 1 < len(paras) and paras[i + 1].startswith("    "):
            continue
        if not re.search(r"[.!?:)\]*”\"]$", p):
            bad.append(excerpt(p[-90:], 90))
    return [
        Check(
            group,
            "Párrafos que terminan sin puntuación",
            REVIEW if bad else OK,
            " | ".join(f"«…{b}»" for b in bad),
        )
    ]


def audit(text: str) -> list[Check]:
    checks: list[Check] = []
    for fn in (
        check_table2,
        check_table3,
        check_table4,
        check_inline_numbers,
        check_presence,
        check_risk_paragraphs,
        check_absences,
        check_completeness,
        check_paragraph_endings,
    ):
        checks.extend(fn(text))
    return checks


def render(checks: list[Check], source: str) -> str:
    counts = {s: sum(c.status == s for c in checks) for s in (OK, FAIL, REVIEW)}
    lines = [
        "# Auditoría F2.G2 del manuscrito",
        "",
        f"Archivo: `{source}` · checklist: `docs/plan_fase2_paper.md` §7-bis",
        "",
        f"**{counts[OK]} OK · {counts[FAIL]} FALLA · {counts[REVIEW]} REVISAR**",
        "",
    ]
    group = None
    for c in checks:
        if c.group != group:
            group = c.group
            lines += ["", f"## {group}", ""]
        mark = {OK: "✅", FAIL: "❌", REVIEW: "👁"}[c.status]
        lines.append(f"- {mark} **{c.name}** — {c.status}" + (f": {c.detail}" if c.detail else ""))
    return "\n".join(lines) + "\n"


def main() -> None:
    ensure_utf8_stdio()
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("manuscript", help="manuscrito en Markdown")
    parser.add_argument("--out", help="escribir el reporte en este archivo")
    args = parser.parse_args()
    with open(args.manuscript, encoding="utf-8") as fh:
        text = fh.read()
    checks = audit(text)
    report = render(checks, args.manuscript)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            fh.write(report)
    print(report)
    sys.exit(1 if any(c.status == FAIL for c in checks) else 0)


if __name__ == "__main__":
    main()
