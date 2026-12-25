"""Unit tests for the deterministic, read-only AI-ism & synthetic prose gate."""
from __future__ import annotations

import json
from pathlib import Path

from limbo_audit import (
    ALL_AIISM_CODES,
    CANONICAL_MANUSCRIPT_TEX,
    AiismAuditResult,
    audit_aiisms,
    evaluate_canonical_and_adversarial,
    mask_latex_and_markdown,
    read_text_resilient,
    run_audit,
)
from limbo_audit.cli import main


def test_all_five_categories_and_exact_line_col_offsets() -> None:
    text = (
        "In recent years, multi-site phantom protocols expanded rapidly.\n"
        "We delve into boundary variance across coils.\n"
        "This effect is not merely noise; it is a physical bias.\n"
        "The gating step trims tail error, underscoring the readiness of the estimator.\n"
        "Calibration --- an essential step --- enforces stability while operators systematically inspect systematic drift.\n"
    )
    res = audit_aiisms(text, filename="draft.tex")
    assert isinstance(res, AiismAuditResult)
    codes = {f.code for f in res.findings}
    assert set(ALL_AIISM_CODES).issubset(codes)

    # Exact line:col verification
    opener_hits = [f for f in res.findings if f.code == "LIMBO-AIISM-OPENER"]
    assert len(opener_hits) == 1
    assert (opener_hits[0].file, opener_hits[0].line, opener_hits[0].col) == ("draft.tex", 1, 1)

    lex_hits = [f for f in res.findings if f.code == "LIMBO-AIISM-LEXICAL"]
    assert len(lex_hits) == 1
    assert (lex_hits[0].line, lex_hits[0].col) == (2, 4)  # "We delve" -> col 4
    assert lex_hits[0].snippet == "delve"

    bin_hits = [f for f in res.findings if f.code == "LIMBO-AIISM-BINARY"]
    assert len(bin_hits) == 1
    assert (bin_hits[0].line, bin_hits[0].col) == (3, 16)  # "not merely..."

    part_hits = [f for f in res.findings if f.code == "LIMBO-AIISM-PARTICIPIAL"]
    assert len(part_hits) == 1
    assert part_hits[0].line == 4
    assert ", underscoring" in part_hits[0].snippet

    cad_hits = [f for f in res.findings if f.code == "LIMBO-AIISM-CADENCE"]
    assert len(cad_hits) >= 2  # em-dash density + same-root repetition
    assert any("em-dash" in h.rule.lower() for h in cad_hits)
    assert any("same-root" in h.rule.lower() for h in cad_hits)

    # JSON serialization schema check
    d = res.to_dict()
    assert d["word_count"] == res.word_count
    assert d["aiisms_per_1k_words"] == res.aiisms_per_1k_words
    assert set(d["counts_by_category"].keys()) == {
        "lexical",
        "binary",
        "participial",
        "opener",
        "cadence",
    }
    assert len(d["findings"]) == len(res.findings)


def test_latex_and_markdown_masking_zero_false_positives_and_exact_offsets() -> None:
    doc = (
        "% delve tapestry pivotal In recent years, not merely X; it is Y\n"
        "<!-- delve seamless holistic -->\n"
        "Escaped percent 95\\% stays prose while $f_{\\text{delve}}$ is masked.\n"
        "Display math $$\\text{pivotal} + \\text{tapestry}$$ and \\[\\text{harness}\\] remain hidden.\n"
        "\\begin{equation}\n"
        "  \\text{multifaceted} = \\text{nuanced}\n"
        "\\end{equation}\n"
        "\\begin{align}\n"
        "  \\text{interplay} &= \\text{paramount}\n"
        "\\end{align}\n"
        "\\begin{verbatim}\n"
        "In recent years, we delve seamlessly into the tapestry.\n"
        "\\end{verbatim}\n"
        "```python\n"
        "# delve pivotal showcase\n"
        "x = 'not merely a; it is b'\n"
        "```\n"
        "Inline code `delve tapestry` and cites \\cite{delve2024pivotal}, \\ref{sec:landscape}, "
        "\\eqref{eq:interplay}, \\label{fig:tapestry}, \\url{https://example.org/delve}, "
        "\\href{https://example.org/realm}{delve realm}, [@delve2024].\n"
        "After all excluded blocks, we delve once.\n"
    )
    masked = mask_latex_and_markdown(doc)
    assert len(masked) == len(doc)
    assert masked.count("\n") == doc.count("\n")

    res = audit_aiisms(doc, filename="masked.tex")
    # Only line 19 ("After all excluded blocks, we delve once.") should trigger
    assert len(res.findings) == 1
    hit = res.findings[0]
    assert hit.code == "LIMBO-AIISM-LEXICAL"
    assert hit.snippet == "delve"
    assert hit.line == 19
    assert hit.col == 31  # "After all excluded blocks, we delve once." -> col 31


def test_scientific_domain_guard_allowlist_and_inline_suppression() -> None:
    scientific_prose = (
        "Our robust model uses a comprehensive framework with critical thresholds "
        "yielding statistically significant gains across cohorts.\n"
        "We delve into this deliberately. % limbo-audit: ignore-aiism\n"
        "<!-- limbo-audit: ignore-aiism -->\n"
        "Another pivotal sentence suppressed by preceding HTML comment.\n"
        "The energy landscape and spin interplay remain physical terms here.\n"
    )
    # Without custom allowlist, only landscape + interplay on line 5 fire (robust/critical/comprehensive/significant/model/framework never fire)
    res_default = audit_aiisms(scientific_prose, filename="physics.tex")
    flagged_words = {f.snippet.lower() for f in res_default.findings}
    assert flagged_words == {"landscape", "interplay"}

    # With custom allowlist, zero findings
    res_allowed = audit_aiisms(
        scientific_prose,
        filename="physics.tex",
        allowlist={"landscape", "interplay"},
    )
    assert len(res_allowed.findings) == 0
    assert res_allowed.passed is True
    assert res_allowed.status == "PASS"


def test_resilient_latin1_file_reading(tmp_path: Path) -> None:
    latin_tex = tmp_path / "wild_latin1.tex"
    # Contains Latin-1 non-UTF-8 byte 0xe9 ('é') plus an AI-ism
    latin_tex.write_bytes(b"Caf\xe9 measurements delve into thermal drift.\n")
    text = read_text_resilient(latin_tex)
    assert "Café" in text
    res = audit_aiisms(text, filename=latin_tex.name)
    assert any(f.code == "LIMBO-AIISM-LEXICAL" and f.snippet == "delve" for f in res.findings)


def test_cli_check_aiisms_exit_codes_dir_discovery_and_json(tmp_path: Path, capsys) -> None:
    proj = tmp_path / "paper_ws"
    proj.mkdir()
    (proj / "tests").mkdir()

    # Boilerplate & tests/ MUST be skipped under --dir
    (proj / "README.md").write_text("We delve seamlessly into a pivotal tapestry.\n", encoding="utf-8")
    (proj / "CITATIONS.md").write_text("In recent years, we leverage nuances.\n", encoding="utf-8")
    (proj / "PROVISIONAL_LEDGER.md").write_text("At its core, this is pivotal.\n", encoding="utf-8")
    (proj / "ASSUMPTIONS.md").write_text("Moreover, we embark on a realm.\n", encoding="utf-8")
    (proj / "tests" / "test_notes.md").write_text("We delve into tapestry.\n", encoding="utf-8")

    # Clean manuscript file
    clean_tex = proj / "main.tex"
    clean_tex.write_text(
        "\\section{Methods}\nOur robust model reached 94.2\\% accuracy across 76 scans.\n",
        encoding="utf-8",
    )

    rc_clean = main(["check-aiisms", "--dir", str(proj), "--strict", "--json"])
    assert rc_clean == 0
    payload_clean = json.loads(capsys.readouterr().out)
    assert payload_clean["passed"] is True
    assert payload_clean["total_findings"] == 0
    assert payload_clean["files"] == ["main.tex"]

    # Add a trapped manuscript file
    trap_tex = tmp_path / "trapped.tex"
    trap_tex.write_text(
        "In recent years, we delve into this landscape, underscoring its importance.\n",
        encoding="utf-8",
    )

    # Default mode exits 0 (advisory) and prints exact file:line:col diagnostics
    rc_default = main(["check-aiisms", str(trap_tex)])
    out_default = capsys.readouterr().out
    assert rc_default == 0
    assert "LIMBO-AIISM-OPENER" in out_default
    assert "LIMBO-AIISM-LEXICAL" in out_default
    assert "LIMBO-AIISM-PARTICIPIAL" in out_default
    assert f"{trap_tex}:1:1:" in out_default

    # --strict exits 1 on WARN findings
    rc_strict = main(["check-aiisms", str(trap_tex), "--strict", "--json"])
    assert rc_strict == 1
    payload_strict = json.loads(capsys.readouterr().out)
    assert payload_strict["passed"] is False
    assert payload_strict["warning_count"] >= 3
    assert payload_strict["aiisms_per_1k_words"] > 0.0

    # --max-density exits 1 when exceeded
    rc_density = main(["check-aiisms", str(trap_tex), "--max-density", "1.0"])
    _ = capsys.readouterr()
    assert rc_density == 1

    # --allow suppresses specific terms
    allow_tex = tmp_path / "allow_only.tex"
    allow_tex.write_text("The energy landscape determines phase stability.\n", encoding="utf-8")
    assert main(["check-aiisms", str(allow_tex), "--strict"]) == 1
    _ = capsys.readouterr()
    assert main(["check-aiisms", str(allow_tex), "--strict", "--allow", "landscape"]) == 0
    _ = capsys.readouterr()


def test_clean_room_canonical_and_seeded_audit_report() -> None:
    canonical_res = audit_aiisms(CANONICAL_MANUSCRIPT_TEX, filename="canonical.tex")
    assert len(canonical_res.findings) == 0
    assert canonical_res.word_count > 100

    bundle = evaluate_canonical_and_adversarial(seed=42)
    assert bundle.aiism_false_positives == 0
    assert bundle.aiism_trap_recall == 1.0
    assert bundle.adversarial_fault_recall == 1.0

    report = run_audit(seed=42)
    assert report.status == "PASS"
    assert report.metrics["aiism_trap_recall"] == 1.0


def test_masking_latex_quotes_param_newcommand_and_markdown_currency() -> None:
    tex_quotes = (
        "We define ``trust'' to delve into the intricate tapestry, "
        "underscoring the ``action'' metric.\n"
    )
    res_quotes = audit_aiisms(tex_quotes, filename="paper.tex")
    assert res_quotes.word_count >= 10
    snippets = {f.snippet.lower() for f in res_quotes.findings}
    assert "delve" in snippets
    assert "tapestry" in snippets

    param_macro = (
        "\\newcommand{\\foo}[1]{We delve into the intricate tapestry of #1.}\n"
        "\\renewcommand{\\bar}[2][default]{Seamless holistic #1 and #2.}\n"
        "Plain prose stays visible.\n"
    )
    res_macro = audit_aiisms(param_macro, filename="macros.tex")
    assert res_macro.findings == ()

    md_currency = (
        "Plans cost $19 and $650 per year; we delve into the pricing tier.\n"
        "Range $10–$20 stays visible, while inline math $f_{\\text{delve}} = 1$ is masked.\n"
        "Costs $50 and we compute $x^2$ seamlessly.\n"
    )
    res_md = audit_aiisms(md_currency, filename="pricing.md")
    md_snippets = {f.snippet.lower() for f in res_md.findings}
    assert "delve" in md_snippets
    assert "seamlessly" in md_snippets
    masked_md = mask_latex_and_markdown(md_currency, is_markdown=True)
    assert "$19" in masked_md and "$650" in masked_md
    assert "$f_{\\text{delve}} = 1$" not in masked_md
    assert "$x^2$" not in masked_md


def test_merge_aiism_results_reevaluates_em_dash_density() -> None:
    from limbo_audit import merge_aiism_results

    vocab = (
        "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten",
        "red", "blue", "green", "gold", "gray", "cyan", "lime", "pink", "plum", "teal",
        "north", "south", "east", "west", "left", "right", "high", "low", "wide", "deep",
    )

    def _prose(n: int) -> str:
        return " ".join(vocab[i % len(vocab)] for i in range(n))

    intro = audit_aiisms("Alpha --- beta gamma delta epsilon.\n", filename="intro.tex")
    assert any("em-dash density" in f.rule.lower() for f in intro.findings)
    body = audit_aiisms(_prose(600) + ".\n", filename="body.tex")

    merged_ok = merge_aiism_results([intro, body], max_em_dashes_per_1k_words=4.0, strict=True)
    assert merged_ok.em_dash_count == 1
    assert merged_ok.em_dashes_per_1k_words <= 4.0
    assert merged_ok.findings == ()
    assert merged_ok.counts_by_category["cadence"] == 0
    assert merged_ok.passed is True

    # Aggregate excess when no single file exceeded its own threshold
    p1 = audit_aiisms(_prose(249) + " --- tail.\n", filename="p1.tex")
    p2 = audit_aiisms(_prose(249) + " --- tail.\n", filename="p2.tex")
    merged_bad = merge_aiism_results([p1, p2], max_em_dashes_per_1k_words=2.0, strict=True)
    assert merged_bad.em_dash_count == 2
    assert len(merged_bad.findings) == 1
    assert merged_bad.findings[0].severity == "WARN"
    assert "4.0/1k words > 2.0/1k limit" in merged_bad.findings[0].rule
    assert merged_bad.counts_by_category["cadence"] == 1
    assert merged_bad.passed is False

