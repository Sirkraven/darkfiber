"""Tests for darkfiber.manuscript_audit.

The real manuscript is not in the repo (gitignored until submission), so the
table checks run against a synthetic Table 3 built from the frozen series:
the correct table must pass, and moving a single digit must fail that cell.
"""

from __future__ import annotations

from darkfiber.manuscript_audit import (
    FAIL,
    OK,
    check_completeness,
    check_paragraph_endings,
    check_presence,
    check_table3,
    check_table4,
    expected_values,
    rounds_to,
)
from darkfiber.paper_figures import DISPLAY_NAMES
from darkfiber.series_robustness import ARRAY_IDS


def test_rounds_to_matches_displayed_precision():
    assert rounds_to("1.50", 1.5)
    assert rounds_to("0.7381", 0.7380952380952381)
    assert rounds_to("−0.3805", -0.38053)
    assert rounds_to("40,320", 40320)
    assert not rounds_to("0.7382", 0.7380952380952381)
    assert not rounds_to("3.52", 3.5061978766918225)


def _table3(override: dict[str, str] | None = None) -> str:
    exp = expected_values()
    lines = [
        "**Table 3.** Measured detection floors.",
        "",
        "| Installation | Lower step | Upper step | SNR50 | Propagated envelope |",
        "|---|---|---|---|---|",
    ]
    for array_id in ARRAY_IDS:
        lo, hi = exp["brackets"][array_id]
        env_lo, env_hi = exp["envelope"][array_id]
        snr50 = (override or {}).get(array_id, f"{exp['point'][array_id]:.4f}")
        lines.append(
            f"| {DISPLAY_NAMES[array_id]} | {lo['hits']}/{lo['n']} at SNR {lo['snr']:g} "
            f"| {hi['hits']}/{hi['n']} at SNR {hi['snr']:g} | {snr50} "
            f"| [{env_lo:.4f}, {env_hi:.4f}] |"
        )
    return "\n".join(lines) + "\n"


def test_table3_built_from_frozen_series_passes():
    checks = check_table3(_table3())
    assert len(checks) == len(ARRAY_IDS)
    assert all(c.status == OK for c in checks), [c.detail for c in checks if c.status != OK]


def test_one_digit_moved_fails_that_cell_only():
    checks = check_table3(_table3({"monterey_bay": "1.60"}))
    failed = [c for c in checks if c.status == FAIL]
    assert [c.name for c in failed] == ["monterey_bay"]
    assert "SNR50" in failed[0].detail


def test_table4_rejects_wrong_sign():
    corr = expected_values()["correlations"]
    rows = "\n".join(
        f"| {label} | {corr[proxy]['rho']:+.4f} | {corr[proxy]['p_exact']:.4f} |"
        for label, proxy in (
            ("Channel count", "n_ch"),
            ("Channel spacing", "dx"),
            ("Array aperture", "aperture_m"),
            ("Sampling rate", "fs"),
        )
    )
    table = "**Table 4.** x\n\n| Parameter | Spearman ρ | p (exact) |\n|---|---|---|\n" + rows
    assert all(c.status == OK for c in check_table4(table))
    rho = corr["n_ch"]["rho"]
    bad = table.replace(f"{rho:+.4f}", f"{-rho:+.4f}", 1)
    failed = [c.name for c in check_table4(bad) if c.status == FAIL]
    assert failed == ["Channel count"]


def test_placeholders_and_short_bibliography_fail():
    text = (
        "Author *[AFILIACIÓN]*\n\nSee Doe et al., 2020.\n\n## References\n\n"
        "Doe, J., et al. (2020). A paper.\n"
    )
    checks = check_completeness(text)
    names = {c.name: c.status for c in checks}
    assert any(n.startswith("Corchete abierto") for n in names)
    assert names["Bibliografía ≥ 20"] == FAIL
    assert names["Citas del texto con su referencia"] == OK


def test_citation_without_reference_fails():
    text = "As shown by Roe et al. (2019).\n\n## References\n\nDoe, J. (2020). X.\n"
    check = next(c for c in check_completeness(text) if c.name.startswith("Citas"))
    assert check.status == FAIL
    assert "Roe 2019" in check.detail


def test_missing_limitation_fails():
    items = "\n".join(f"{i}. Limitation {i}." for i in range(1, 14) if i != 7)
    text = f"## 5. Limitations\n\n{items}\n"
    check = next(c for c in check_presence(text) if c.name == "Trece limitaciones")
    assert check.status == FAIL


def test_paragraph_without_final_punctuation_is_flagged():
    text = "## 1. Intro\n\nA complete sentence.\n\nA sentence that stops here\n"
    assert check_paragraph_endings(text)[0].status != OK
