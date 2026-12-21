"""Regression tests for Round 1 S0/P0 audit fixes in limboAudit."""
from __future__ import annotations

import json
from pathlib import Path

from limbo_audit import cli
from limbo_audit.ci_summary import scan_figures, write_github_outputs


def test_la_01_check_release_rejects_dir_and_bad_json(tmp_path: Path, capsys) -> None:
    cfg_dir = tmp_path / "cfg_dir"
    cfg_dir.mkdir()
    bib = tmp_path / "refs.bib"
    bib.write_text("@article{a, title={T}, author={A}, year={2024}}\n", encoding="utf-8")

    # Directory passed where file expected -> exit code 2, no crash
    rc = cli.main(["check-release", "--config", str(cfg_dir), "--bib", str(bib)])
    assert rc == 2

    # Malformed JSON config -> exit code 2, no crash
    bad_cfg = tmp_path / "release.json"
    bad_cfg.write_text("{not valid json", encoding="utf-8")
    rc = cli.main(["check-release", "--config", str(bad_cfg), "--bib", str(bib)])
    assert rc == 2

    # Non-dict JSON config -> exit code 2, no crash
    list_cfg = tmp_path / "release_list.json"
    list_cfg.write_text(json.dumps([1, 2, 3]), encoding="utf-8")
    rc = cli.main(["check-release", "--config", str(list_cfg), "--bib", str(bib)])
    assert rc == 2


def test_la_01_check_all_handles_bad_release_config_gracefully(tmp_path: Path) -> None:
    (tmp_path / "paper.tex").write_text(
        r"\documentclass{article}\begin{document}Hello \cite{a}.\end{document}" + "\n",
        encoding="utf-8",
    )
    (tmp_path / "refs.bib").write_text(
        "@article{a, title={T}, author={A}, year={2024}}\n",
        encoding="utf-8",
    )
    (tmp_path / "release_config.json").write_text("{broken", encoding="utf-8")

    rc = cli.main(["check-all", str(tmp_path), "--json"])
    assert rc != 0


def test_la_02_scan_figures_rejects_path_traversal_and_abs_paths(tmp_path: Path) -> None:
    secret = tmp_path.parent / f"{tmp_path.name}_outside.png"
    secret.write_bytes(b"png")
    try:
        tex = tmp_path / "main.tex"
        tex.write_text(
            rf"\includegraphics{{{secret}}}" + "\n"
            + rf"\includegraphics{{../{secret.name}}}" + "\n",
            encoding="utf-8",
        )
        total, findings = scan_figures([tex], tmp_path)
        assert total == 2
        assert len(findings) == 2
    finally:
        if secret.exists():
            secret.unlink()


def test_la_04_write_github_outputs_strips_newlines(tmp_path: Path) -> None:
    from limbo_audit.ci_summary import CISummaryReport, RepoScope

    out_file = tmp_path / "github_output.txt"
    scope = RepoScope(
        root=tmp_path,
        tex_files=(),
        md_files=(),
        bib_files=(),
        notebooks=(),
        json_artifacts=(),
        csv_artifacts=(),
    )
    report = CISummaryReport(
        score=100,
        status="PASS",
        profile="default",
        scope=scope,
        engines=[],
        diagnostics=[],
    )
    write_github_outputs(
        report,
        "out.sarif\ninjected=1\r\n",
        str(out_file),
    )
    content = out_file.read_text(encoding="utf-8")
    assert "\ninjected=1" not in content
    assert "\r" not in content
