"""Regression tests for escalated S0/P0 audit fixes in limboAudit."""
from __future__ import annotations

import io
import urllib.error

from limbo_audit.aiisms import audit_aiisms
from limbo_audit.citations import check_identifier_online
from limbo_audit.statcheck import _strip_latex_comments, audit_stat_consistency


class _BodyResp:
    def __init__(self, status: int, body: bytes) -> None:
        self.status = status
        self._body = body

    def read(self, amt: int = -1) -> bytes:
        return self._body if amt < 0 else self._body[:amt]

    def __enter__(self) -> _BodyResp:
        return self

    def __exit__(self, *exc_info: object) -> None:
        return None


def test_markdown_and_numeric_percent_not_stripped_in_statcheck_and_aiisms() -> None:
    res_bad = audit_stat_consistency(
        "In cohort N = 12, 31.0% responded (t(20) = 1.05, p = 0.010; 95% CI [0.90, 0.30])."
    )
    assert res_bad.passed is False
    assert res_bad.grim_checks >= 1
    assert res_bad.stat_tests_checked >= 1
    assert res_bad.ci_checks >= 1
    codes = {f.code for f in res_bad.findings}
    assert {"GRIM_INCONSISTENCY", "DECISION_BOUNDARY_FLIP", "INVERTED_CI_BOUNDS"}.issubset(codes)

    res_clean_md = audit_stat_consistency(
        "In cohort N = 20, 45.0% responded (t(18) = 2.55, p = 0.020; 95% CI [0.22, 0.68]).",
        is_markdown=True,
    )
    assert res_clean_md.passed is True
    assert res_clean_md.grim_checks >= 1
    assert res_clean_md.stat_tests_checked >= 1
    assert res_clean_md.ci_checks >= 1

    # Even consecutive backslashes before % still start a LaTeX comment
    assert _strip_latex_comments(r"x = 1\\% t(20) = 1.05, p = 0.010") == r"x = 1\\"

    ai_res = audit_aiisms(
        "Accuracy improved 95% as we delve into this pivotal, multifaceted tapestry.\n",
        filename="paper.md",
    )
    assert ai_res.word_count == 10
    lexical_text = " ".join(f.snippet.lower() for f in ai_res.findings if f.code == "LIMBO-AIISM-LEXICAL")
    for term in ("delve", "pivotal", "multifaceted", "tapestry"):
        assert term in lexical_text


def test_online_arxiv_rejects_empty_and_error_atom_feeds_and_blocks_ssrf() -> None:
    empty_feed = b'<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom"></feed>'
    error_feed = (
        b'<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom">'
        b"<entry><id>http://arxiv.org/api/errors</id><title>Error</title></entry></feed>"
    )
    valid_feed = (
        b'<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom">'
        b"<entry><id>http://arxiv.org/abs/1905.03222v1</id><title>Real Paper</title></entry></feed>"
    )

    def _missing_abs_empty_api(req, timeout=10.0):  # noqa: ANN001
        if "arxiv.org/abs/" in req.full_url:
            raise urllib.error.HTTPError(req.full_url, 404, "Not Found", hdrs=None, fp=io.BytesIO(b""))
        return _BodyResp(200, empty_feed)

    assert check_identifier_online("arxiv", "9999.99999", urlopen_fn=_missing_abs_empty_api) is False

    def _missing_abs_error_api(req, timeout=10.0):  # noqa: ANN001
        if "arxiv.org/abs/" in req.full_url:
            raise urllib.error.HTTPError(req.full_url, 404, "Not Found", hdrs=None, fp=io.BytesIO(b""))
        return _BodyResp(200, error_feed)

    assert check_identifier_online("arxiv", "9999.99999", urlopen_fn=_missing_abs_error_api) is False

    def _flaky_abs_valid_api(req, timeout=10.0):  # noqa: ANN001
        if "arxiv.org/abs/" in req.full_url:
            raise urllib.error.HTTPError(req.full_url, 503, "Unavailable", hdrs=None, fp=io.BytesIO(b""))
        return _BodyResp(200, valid_feed)

    assert (
        check_identifier_online(
            "arxiv",
            "1905.03222",
            max_retries=1,
            urlopen_fn=_flaky_abs_valid_api,
            sleep_fn=lambda _s: None,
        )
        is True
    )

    called = False

    def _should_not_call(req, timeout=10.0):  # noqa: ANN001
        nonlocal called
        called = True
        return _BodyResp(200, b"ok")

    for bad_url in (
        "file:///etc/passwd",
        "http://127.0.0.1/secret",
        "http://169.254.169.254/latest/meta-data/",
        "http://localhost:8080/admin",
    ):
        assert check_identifier_online("url", bad_url, urlopen_fn=_should_not_call) is False
    assert called is False


def test_safe_redirect_handler_blocks_unsafe_hops_and_allows_public_ip(monkeypatch) -> None:
    import socket
    import urllib.request

    from limbo_audit import citations

    handler = citations._SafeRedirectHandler()
    req = urllib.request.Request("https://example.org/paper")
    fp = io.BytesIO(b"")

    def _fake_getaddrinfo(host, port, *args, **kwargs):
        if host in {"public.example.org", "93.184.216.34"}:
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port or 80))]
        if host == "rebind.example.org":
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port or 80))]
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (host, port or 80))]

    monkeypatch.setattr(citations.socket, "getaddrinfo", _fake_getaddrinfo)

    for bad_target in (
        "http://169.254.169.254/latest/meta-data/",
        "http://127.0.0.1/admin",
        "http://localhost:8080/internal",
        "ftp://public.example.org/file",
        "http://rebind.example.org/secret",
        "//127.0.0.1/relative-bypass",
    ):
        raised = False
        try:
            handler.redirect_request(req, fp, 302, "Found", {}, bad_target)
        except urllib.error.URLError as exc:
            raised = "SSRF" in str(exc)
        assert raised is True, f"Expected redirect to {bad_target!r} to be blocked"

    allowed = handler.redirect_request(
        req, fp, 302, "Found", {}, "https://public.example.org/final"
    )
    assert allowed is not None
    assert allowed.full_url == "https://public.example.org/final"
    assert citations._SAFE_HTTP_OPENER is not None

