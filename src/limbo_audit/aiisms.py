"""Deterministic, Read-Only AI-ism & Synthetic Prose Diagnostic Gate.

Scans LaTeX (``.tex``) and Markdown (``.md``) manuscripts (plus normalized text
from PDF/DOCX extractors) for five deterministic synthetic-prose patterns using
Python stdlib only — zero LLM calls, zero network access, and zero prose
rewriting:

1. ``LIMBO-AIISM-LEXICAL`` (WARN): Stock LLM vocabulary and hollow intensifiers,
   guarded by a scientific domain-term allowlist and inline suppressions.
2. ``LIMBO-AIISM-BINARY`` (WARN): Repetitive binary rhetorical crutches
   (``not X, but Y``, ``not merely X; it is Y``, ``less about X and more about Y``, etc.).
3. ``LIMBO-AIISM-PARTICIPIAL`` (WARN): Trailing participial (``-ing``) summary
   clauses tacked onto sentence ends (``, underscoring ...``, ``, highlighting ...``, etc.).
4. ``LIMBO-AIISM-OPENER`` (WARN): Generic zoom-out openers and throat-clearing
   transitions at sentence/paragraph starts.
5. ``LIMBO-AIISM-CADENCE`` (INFO / WARN): Excessive em-dash density (``---`` / ``—``)
   and same-root content-word repetition within a 15-word prose window.

Before scanning, comments, math environments, inline math, verbatim/code blocks,
citations, references, labels, and URLs are masked in-place with spaces
(preserving ``\\n``) so every reported ``file:line:col`` coordinate is exact.
"""
from __future__ import annotations

import bisect
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# ---------------- Diagnostic Codes & Scientific Guard ----------------

CODE_LEXICAL = "LIMBO-AIISM-LEXICAL"
CODE_BINARY = "LIMBO-AIISM-BINARY"
CODE_PARTICIPIAL = "LIMBO-AIISM-PARTICIPIAL"
CODE_OPENER = "LIMBO-AIISM-OPENER"
CODE_CADENCE = "LIMBO-AIISM-CADENCE"

ALL_AIISM_CODES: tuple[str, ...] = (
    CODE_LEXICAL,
    CODE_BINARY,
    CODE_PARTICIPIAL,
    CODE_OPENER,
    CODE_CADENCE,
)

ALL_AIISM_CATEGORIES: tuple[str, ...] = (
    "lexical",
    "binary",
    "participial",
    "opener",
    "cadence",
)

# Legitimate scientific/technical terms that MUST NOT be flagged as AI-isms
# or same-root cadence noise.
SCIENTIFIC_DOMAIN_ALLOWLIST: frozenset[str] = frozenset(
    {
        "robust",
        "robustness",
        "critical",
        "criticality",
        "comprehensive",
        "significant",
        "significance",
        "significantly",
        "model",
        "models",
        "modeling",
        "modelling",
        "framework",
        "frameworks",
        "coverage",
        "calibration",
        "calibrated",
        "distribution",
        "distributions",
        "parameter",
        "parameters",
        "threshold",
        "thresholds",
        "interval",
        "intervals",
        "variance",
        "correlation",
        "diffusion",
        "perfusion",
        "repeatability",
        "sensitivity",
        "specificity",
        "accuracy",
        "precision",
        "recall",
        "gradient",
        "baseline",
        "protocol",
        "protocols",
        "cohort",
        "patient",
        "patients",
        "voxel",
        "voxels",
        "sample",
        "samples",
        "estimate",
        "estimates",
        "estimation",
        "residual",
        "residuals",
        "matrix",
        "vector",
        "function",
        "equation",
        "experiment",
        "experiments",
        "experimental",
        "clinical",
        "clinical-grade",
        "cohort-level",
        "statistical",
        "statistics",
        "benchmark",
        "benchmarks",
        "dataset",
        "datasets",
        "metric",
        "metrics",
    }
)

# Short and common prose stopwords excluded from 15-word repetition checks.
_STOPWORDS: frozenset[str] = frozenset(
    {
        "about",
        "above",
        "across",
        "after",
        "again",
        "against",
        "almost",
        "alone",
        "along",
        "already",
        "although",
        "always",
        "among",
        "another",
        "around",
        "based",
        "because",
        "become",
        "becomes",
        "before",
        "being",
        "below",
        "between",
        "beyond",
        "cannot",
        "could",
        "during",
        "either",
        "every",
        "figure",
        "first",
        "found",
        "given",
        "group",
        "groups",
        "having",
        "hence",
        "however",
        "indeed",
        "instead",
        "large",
        "later",
        "least",
        "level",
        "levels",
        "likely",
        "lower",
        "major",
        "method",
        "methods",
        "might",
        "minor",
        "never",
        "noise",
        "number",
        "often",
        "order",
        "other",
        "others",
        "paper",
        "point",
        "points",
        "prior",
        "quite",
        "range",
        "rates",
        "rather",
        "result",
        "results",
        "scale",
        "score",
        "scores",
        "second",
        "section",
        "several",
        "shall",
        "should",
        "shown",
        "shows",
        "since",
        "small",
        "state",
        "still",
        "study",
        "table",
        "their",
        "there",
        "these",
        "third",
        "those",
        "three",
        "through",
        "total",
        "under",
        "until",
        "upper",
        "using",
        "value",
        "values",
        "where",
        "whereas",
        "which",
        "while",
        "whose",
        "within",
        "without",
        "would",
        "yield",
        "yielding",
    }
)


# ---------------- Dataclasses ----------------


@dataclass(frozen=True)
class AiismFinding:
    """Single deterministic AI-ism or synthetic-prose diagnostic."""

    file: str
    line: int
    col: int
    code: str
    severity: str
    category: str
    snippet: str
    rule: str
    page: int | None = None

    def format_diagnostic(self) -> str:
        """Render exact ``file:line:col: [SEVERITY] CODE: "snippet" — rule`` line."""
        clean_snippet = " ".join(self.snippet.split())
        if len(clean_snippet) > 100:
            clean_snippet = clean_snippet[:97] + "..."
        return (
            f'{self.file}:{self.line}:{self.col}: '
            f'[{self.severity}] {self.code}: "{clean_snippet}" — {self.rule}'
        )

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "file": self.file,
            "line": self.line,
            "col": self.col,
            "location": f"{self.file}:{self.line}:{self.col}",
            "code": self.code,
            "severity": self.severity,
            "category": self.category,
            "snippet": self.snippet,
            "rule": self.rule,
        }
        if self.page is not None:
            payload["page"] = self.page
        return payload


@dataclass(frozen=True)
class AiismAuditResult:
    """Structured output from the deterministic AI-ism & synthetic-prose gate."""

    findings: tuple[AiismFinding, ...]
    counts_by_category: dict[str, int]
    word_count: int
    aiisms_per_1k_words: float
    passed: bool
    em_dash_count: int = 0
    em_dashes_per_1k_words: float = 0.0
    max_em_dashes_per_1k_words: float = 4.0
    max_density: float | None = None
    strict: bool = False

    @property
    def error_count(self) -> int:
        return sum(1 for f in self.findings if f.severity == "ERROR")

    @property
    def warning_count(self) -> int:
        return sum(1 for f in self.findings if f.severity == "WARN")

    @property
    def info_count(self) -> int:
        return sum(1 for f in self.findings if f.severity == "INFO")

    @property
    def counts_by_code(self) -> dict[str, int]:
        counts = {code: 0 for code in ALL_AIISM_CODES}
        for f in self.findings:
            counts[f.code] = counts.get(f.code, 0) + 1
        return counts

    @property
    def status(self) -> str:
        """Zero-denominator honest status: ``N/A``, ``PASS``, ``WARN``, or ``FAIL``."""
        if self.word_count == 0:
            return "N/A"
        if not self.passed:
            return "FAIL"
        if self.findings:
            return "WARN"
        return "PASS"

    def to_dict(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "status": self.status,
            "word_count": self.word_count,
            "total_findings": len(self.findings),
            "error_count": self.error_count,
            "warning_count": self.warning_count,
            "info_count": self.info_count,
            "aiisms_per_1k_words": self.aiisms_per_1k_words,
            "em_dash_count": self.em_dash_count,
            "em_dashes_per_1k_words": self.em_dashes_per_1k_words,
            "max_em_dashes_per_1k_words": self.max_em_dashes_per_1k_words,
            "max_density": self.max_density,
            "strict": self.strict,
            "counts_by_category": dict(self.counts_by_category),
            "counts_by_code": self.counts_by_code,
            "findings": [f.to_dict() for f in self.findings],
        }


# ---------------- Resilient Text I/O ----------------


def read_text_resilient(path: str | Path) -> str:
    """Read text with UTF-8-SIG -> UTF-8 -> CP1252 -> Latin-1 fallback (never raises UnicodeDecodeError)."""
    raw = Path(path).read_bytes()
    for enc in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1", errors="replace")


# ---------------- Offset-Preserving LaTeX & Markdown Masking ----------------

_IGNORE_COMMENT_RE = re.compile(
    r"(?:(?<!\\)(?:\\\\)*%\s*limbo-audit:\s*ignore-aiism\b|<!--\s*limbo-audit:\s*ignore-aiism\s*-->)",
    re.IGNORECASE,
)

_VERBATIM_ENV_RE = re.compile(
    r"\\begin\{(verbatim\*?|lstlisting|minted|alltt)\}(?:\[[^\]]*\])?(?:\{[^}]*\})?.*?\\end\{\1\}",
    re.DOTALL,
)
_INLINE_VERB_RE = re.compile(r"\\verb\*?([^A-Za-z\s])[^\n]*?\1")
_FENCED_CODE_RE = re.compile(r"(^[ \t]*(`{3,}|~{3,})[^\n]*\n.*?^[ \t]*\2[ \t]*$)", re.MULTILINE | re.DOTALL)
_INLINE_CODE_RE = re.compile(r"(`+)([^`\n]+?)\1")
_SINGLE_INLINE_CODE_RE = re.compile(r"(?<!`)`(?!`)([^`\n]+?)(?<!`)`(?!`)")
_HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)

_MATH_ENV_RE = re.compile(
    r"\\begin\{(equation\*?|align\*?|gather\*?|multline\*?|eqnarray\*?|flalign\*?|alignat\*?|math|displaymath)\}.*?\\end\{\1\}",
    re.DOTALL,
)
_DISPLAY_DOLLAR_RE = re.compile(r"(?<!\\)\$\$.*?(?<!\\)\$\$", re.DOTALL)
_DISPLAY_BRACKET_RE = re.compile(r"\\\[.*?\\\]", re.DOTALL)
_INLINE_PAREN_RE = re.compile(r"\\\(.*?\\\)", re.DOTALL)

_PREAMBLE_CMD_RE = re.compile(
    r"\\(?:documentclass|usepackage|newcommand|renewcommand|providecommand|DeclareMathOperator|"
    r"bibliographystyle|bibliography|addbibresource|input|include|graphicspath)"
    r"\*?(?:\[[^\]]*\])*(?:\{[^{}]*\})*",
)

_CITE_REF_URL_SINGLE_RE = re.compile(
    r"\\(?:cite[a-zA-Z*]*|ref|eqref|pageref|autoref|cref|Cref|label|url|nolinkurl)"
    r"(?:\[[^\]]*\])*\s*\{[^{}]*\}",
)
_HREF_RE = re.compile(r"\\href\s*\{[^{}]*\}\s*\{[^{}]*\}")
_PANDOC_CITE_RE = re.compile(r"\[[^\]\n]*@[A-Za-z0-9_:.+-]+[^\]\n]*\]")
_BARE_URL_RE = re.compile(r"https?://[^\s<>)\]}\"']+")
_MD_LINK_TARGET_RE = re.compile(r"\]\((?:https?://|mailto:|#)[^)\n]+\)")


def _mask_span(chars: list[str], start: int, end: int) -> None:
    """Replace characters in ``[start, end)`` with spaces while preserving newlines."""
    for idx in range(start, end):
        if chars[idx] != "\n":
            chars[idx] = " "


def _mask_regex(chars: list[str], pattern: re.Pattern[str]) -> None:
    text = "".join(chars)
    for m in pattern.finditer(text):
        _mask_span(chars, m.start(), m.end())


def _mask_latex_comments(chars: list[str], *, is_markdown: bool = False) -> None:
    """Mask unescaped ``%`` to end of line while preserving ``\\%`` and numeric percentages."""
    if is_markdown:
        return
    n = len(chars)
    i = 0
    while i < n:
        ch = chars[i]
        if ch == "%":
            # Count consecutive preceding backslashes
            bs = 0
            j = i - 1
            while j >= 0 and chars[j] == "\\":
                bs += 1
                j -= 1
            if bs % 2 == 0 and not (i > 0 and chars[i - 1].isdigit()):
                while i < n and chars[i] != "\n":
                    chars[i] = " "
                    i += 1
                continue
        i += 1


_MD_CURRENCY_START_RE = re.compile(r"\d+(?:,\d{3})*(?:\.\d+)?[,;:.]?\s+[A-Za-z]")


def _mask_inline_dollar_math(chars: list[str], *, is_markdown: bool = False) -> None:
    """Mask single-dollar ``$...$`` inline math without crossing blank lines or ``\\$``."""
    n = len(chars)
    i = 0
    while i < n:
        if chars[i] == "$":
            bs = 0
            j = i - 1
            while j >= 0 and chars[j] == "\\":
                bs += 1
                j -= 1
            if bs % 2 == 1:
                i += 1
                continue
            if i + 1 < n and chars[i + 1] == "$":
                i += 2
                continue
            if is_markdown:
                if i + 1 >= n or chars[i + 1].isspace():
                    i += 1
                    continue
                if chars[i + 1].isdigit():
                    rest = "".join(chars[i + 1 : min(n, i + 40)])
                    if _MD_CURRENCY_START_RE.match(rest):
                        i += 1
                        continue
            # Find matching unescaped closing `$` without crossing a blank line
            k = i + 1
            closed = -1
            while k < n:
                if chars[k] == "\n" and k + 1 < n and chars[k + 1] == "\n":
                    break
                if chars[k] == "$":
                    kbs = 0
                    p = k - 1
                    while p >= 0 and chars[p] == "\\":
                        kbs += 1
                        p -= 1
                    if kbs % 2 == 0:
                        if is_markdown:
                            prev_is_space = k > 0 and chars[k - 1].isspace()
                            next_is_digit = k + 1 < n and chars[k + 1].isdigit()
                            if prev_is_space or next_is_digit:
                                k += 1
                                continue
                        closed = k
                        break
                k += 1
            if closed != -1:
                _mask_span(chars, i, closed + 1)
                i = closed + 1
                continue
        i += 1


def _find_suppressed_lines(text: str) -> set[int]:
    """Return 1-indexed line numbers suppressed via ``limbo-audit: ignore-aiism`` comments."""
    suppressed: set[int] = set()
    for line_no, raw_line in enumerate(text.splitlines(), start=1):
        m = _IGNORE_COMMENT_RE.search(raw_line)
        if not m:
            continue
        suppressed.add(line_no)
        # If the comment sits on its own line, also suppress the immediately following line.
        if raw_line[: m.start()].strip() == "":
            suppressed.add(line_no + 1)
    return suppressed


def _mask_balanced_braces(chars: list[str], start: int) -> int:
    """Mask a single ``{...}`` brace-balanced group starting at ``start``; return end index."""
    n = len(chars)
    if start >= n or chars[start] != "{":
        return start
    depth = 0
    i = start
    while i < n:
        ch = chars[i]
        if ch == "\\" and i + 1 < n:
            i += 2
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                _mask_span(chars, start, i + 1)
                return i + 1
        i += 1
    return start


_LATEX_MASK_CMD_RE = re.compile(
    r"\\(?P<cmd>cite[a-zA-Z*]*|ref|eqref|pageref|autoref|cref|Cref|label|url|nolinkurl|href|"
    r"documentclass|usepackage|newcommand|renewcommand|providecommand|DeclareMathOperator|"
    r"bibliographystyle|bibliography|addbibresource|input|include|graphicspath)\*?",
)


def _skip_optional_bracket_args(chars: list[str], pos: int, max_args: int = 3) -> int:
    """Advance past up to ``max_args`` optional ``[...]`` arguments."""
    n = len(chars)
    for _ in range(max_args):
        while pos < n and chars[pos] in " \t":
            pos += 1
        if pos < n and chars[pos] == "[":
            end_br = pos + 1
            while end_br < n and chars[end_br] != "]" and chars[end_br] != "\n":
                end_br += 1
            if end_br < n and chars[end_br] == "]":
                pos = end_br + 1
                continue
        break
    return pos


def _mask_latex_commands_balanced(chars: list[str]) -> None:
    """Mask citations, references, labels, URLs, ``\\href{}{}``, and preamble macros with balanced braces."""
    text = "".join(chars)
    n = len(chars)
    two_arg_cmds = {"href", "newcommand", "renewcommand", "providecommand", "DeclareMathOperator"}
    macro_def_cmds = {"newcommand", "renewcommand", "providecommand"}
    for m in _LATEX_MASK_CMD_RE.finditer(text):
        cmd_start = m.start()
        cmd_name = m.group("cmd").rstrip("*")
        pos = _skip_optional_bracket_args(chars, m.end(), max_args=3)
        n_brace_args = 2 if cmd_name in two_arg_cmds else 1
        matched_any_arg = False
        for arg_idx in range(n_brace_args):
            scan_pos = pos
            if arg_idx > 0 and cmd_name in macro_def_cmds:
                # Skip parameterized macro arg count/default, e.g. \newcommand{\foo}[1][opt]{...}
                scan_pos = _skip_optional_bracket_args(chars, scan_pos, max_args=2)
            while scan_pos < n and chars[scan_pos] in " \t":
                scan_pos += 1
            if scan_pos < n and chars[scan_pos] == "{":
                new_pos = _mask_balanced_braces(chars, scan_pos)
                if new_pos > scan_pos:
                    matched_any_arg = True
                    pos = new_pos
                    continue
            break
        if matched_any_arg:
            _mask_span(chars, cmd_start, pos)


_ENV_TAG_RE = re.compile(r"\\(?:begin|end)\{[A-Za-z0-9_*]+\}(?:\[[^\]]*\])?")


def mask_latex_and_markdown(text: str, *, is_markdown: bool = False) -> str:
    """Mask comments, math, code/verbatim, citations, labels, and URLs with equal-length spaces.

    Newlines are always preserved so character offsets map 1-to-1 to original ``line:col``.
    """
    chars = list(text)

    # 1. Verbatim & code blocks first (comments/math inside code are literal)
    _mask_regex(chars, _VERBATIM_ENV_RE)
    _mask_regex(chars, _INLINE_VERB_RE)
    _mask_regex(chars, _FENCED_CODE_RE)
    _mask_regex(chars, _INLINE_CODE_RE if is_markdown else _SINGLE_INLINE_CODE_RE)

    # 2. Comments (HTML & unescaped LaTeX `%`)
    _mask_regex(chars, _HTML_COMMENT_RE)
    _mask_latex_comments(chars, is_markdown=is_markdown)

    # 3. Display & inline math
    _mask_regex(chars, _MATH_ENV_RE)
    _mask_regex(chars, _DISPLAY_DOLLAR_RE)
    _mask_regex(chars, _DISPLAY_BRACKET_RE)
    _mask_regex(chars, _INLINE_PAREN_RE)
    _mask_inline_dollar_math(chars, is_markdown=is_markdown)

    # 4. Citations, references, labels, URLs, environment tags, and LaTeX preamble commands
    _mask_latex_commands_balanced(chars)
    _mask_regex(chars, _HREF_RE)
    _mask_regex(chars, _CITE_REF_URL_SINGLE_RE)
    _mask_regex(chars, _PANDOC_CITE_RE)
    _mask_regex(chars, _BARE_URL_RE)
    _mask_regex(chars, _MD_LINK_TARGET_RE)
    _mask_regex(chars, _PREAMBLE_CMD_RE)
    _mask_regex(chars, _ENV_TAG_RE)

    return "".join(chars)


# ---------------- Line/Col Index Helper ----------------


def _build_line_starts(text: str) -> list[int]:
    starts = [0]
    for m in re.finditer(r"\n", text):
        starts.append(m.end())
    return starts


def _offset_to_line_col(line_starts: Sequence[int], offset: int) -> tuple[int, int]:
    idx = bisect.bisect_right(line_starts, offset) - 1
    line = idx + 1
    col = (offset - line_starts[idx]) + 1
    return line, col


# ---------------- Deterministic Pattern Bank ----------------

# 1. Lexical buzzwords & hollow intensifiers (base lemma -> regex variants)
_LEXICAL_TERMS: tuple[tuple[str, str], ...] = (
    ("delve", r"delv(?:e|es|ed|ing)"),
    ("underscore", r"underscor(?:e|es|ed|ing)"),
    ("tapestry", r"tapestr(?:y|ies)"),
    ("pivotal", r"pivotal"),
    ("multifaceted", r"multifaceted"),
    ("nuanced", r"nuanced"),
    ("foster", r"foster(?:s|ed|ing)?"),
    ("leverage", r"leverag(?:e|es|ed|ing)"),
    ("seamless", r"seamless(?:ly)?"),
    ("holistic", r"holistic(?:ally)?"),
    ("transformative", r"transformative"),
    ("testament", r"testament"),
    ("intricate", r"intricate(?:ly)?"),
    ("interplay", r"interplay"),
    ("paradigm shift", r"paradigm\s+shifts?"),
    ("landscape", r"landscapes?"),
    ("realm", r"realms?"),
    ("embark", r"embark(?:s|ed|ing)?"),
    ("spearhead", r"spearhead(?:s|ed|ing)?"),
    ("illuminate", r"illuminat(?:e|es|ed|ing)"),
    ("bolster", r"bolster(?:s|ed|ing)?"),
    ("harness", r"harness(?:es|ed|ing)?"),
    ("showcase", r"showcas(?:e|es|ed|ing)"),
    ("paramount", r"paramount"),
    ("arguably", r"arguably"),
    ("crucially", r"crucially"),
    ("notably", r"notably"),
    ("remarkably", r"remarkably"),
)

_LEXICAL_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (
        lemma,
        re.compile(rf"(?<![\\A-Za-z0-9_])(?:{pat})(?![A-Za-z0-9_])", re.IGNORECASE),
    )
    for lemma, pat in _LEXICAL_TERMS
)

# 2. Repetitive binary rhetorical crutches
_BINARY_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "Binary rhetorical contrast ('not merely/just X; it is / but Y')",
        re.compile(
            r"(?<![\\A-Za-z0-9_])\bnot\s+(?:merely|just|simply|only)\s+"
            r"[^.;!?\n]{2,90}[,;]\s*(?:but(?:\s+also)?|it\s+is|they\s+are|rather)\b"
            r"[^.;!?\n]{0,60}",
            re.IGNORECASE,
        ),
    ),
    (
        "Binary rhetorical contrast ('not X, but Y')",
        re.compile(
            r"(?<!\bdid\s)(?<!\bdo\s)(?<!\bdoes\s)(?<!\bcould\s)(?<!\bwould\s)(?<!\bshould\s)"
            r"(?<![\\A-Za-z0-9_])\bnot\s+(?!merely\b|just\b|simply\b|only\b)"
            r"[A-Za-z0-9_'\"-]{2,}(?:\s+[A-Za-z0-9_'\"-]{1,}){0,7},\s*but\s+"
            r"(?:rather\s+|also\s+)?[A-Za-z0-9_'\"-]{2,}(?:\s+[A-Za-z0-9_'\"-]{1,}){0,7}",
            re.IGNORECASE,
        ),
    ),
    (
        "Binary rhetorical framing ('less about X and more about Y')",
        re.compile(
            r"(?<![\\A-Za-z0-9_])\bless\s+about\s+[^.;!?\n]{2,70}\s+and\s+more\s+about\s+"
            r"[^.;!?\n]{2,70}",
            re.IGNORECASE,
        ),
    ),
    (
        "Binary rhetorical pivot ('rather than X, it is Y')",
        re.compile(
            r"(?<![\\A-Za-z0-9_])\brather\s+than\s+[^.;!?\n]{2,80},\s*"
            r"(?:it\s+is|they\s+are|this\s+is)\b[^.;!?\n]{0,60}",
            re.IGNORECASE,
        ),
    ),
)

# 3. Trailing participial (`-ing`) summary clauses tacked onto sentence ends
_PARTICIPIAL_RE = re.compile(
    r",\s*(?:(?:thereby|thus|effectively|ultimately)\s+)?"
    r"(?P<verb>underscoring|highlighting|paving\s+the\s+way|ensuring(?:\s+that)?|"
    r"demonstrating\s+(?:the\s+power\s+of|how|that|its|their)|"
    r"fostering|showcasing|illuminating|reinforcing|emphasizing|solidifying|signaling)"
    r"\b[^.;!?\n]{0,140}(?=[.!?\n]|$)",
    re.IGNORECASE,
)

# 4. Generic zoom-out openers and throat-clearing transitions at sentence/paragraph start
_OPENER_START = r"(?:^|(?<=[.!?]\s)|(?<=\n))[ \t]*"
_OPENER_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "Generic zoom-out opener ('In recent years,')",
        re.compile(_OPENER_START + r"In\s+recent\s+years,", re.MULTILINE),
    ),
    (
        "Generic zoom-out opener ('Across the wider sweep of')",
        re.compile(_OPENER_START + r"Across\s+the\s+wider\s+sweep\s+of\b", re.MULTILINE),
    ),
    (
        "Generic zoom-out opener ('In the rapidly evolving field/landscape of')",
        re.compile(
            _OPENER_START + r"In\s+the\s+rapidly\s+evolving\s+(?:field|landscape|world|domain|era)\s+of\b",
            re.MULTILINE,
        ),
    ),
    (
        "Throat-clearing transition ('At its core,')",
        re.compile(_OPENER_START + r"At\s+its\s+core,", re.MULTILINE),
    ),
    (
        "Generic summary transition ('Taken together, these findings')",
        re.compile(_OPENER_START + r"Taken\s+together,\s*these\s+findings\b", re.MULTILINE),
    ),
    (
        "Throat-clearing transition ('It is worth noting that')",
        re.compile(_OPENER_START + r"It\s+is\s+worth\s+noting\s+that\b", re.MULTILINE),
    ),
    (
        "Throat-clearing sentence opener ('Importantly,')",
        re.compile(_OPENER_START + r"Importantly,", re.MULTILINE),
    ),
    (
        "Throat-clearing sentence opener ('Moreover,')",
        re.compile(_OPENER_START + r"Moreover,", re.MULTILINE),
    ),
    (
        "Throat-clearing sentence opener ('Furthermore,')",
        re.compile(_OPENER_START + r"Furthermore,", re.MULTILINE),
    ),
)

# 5. Cadence: em-dashes and prose word tokens
_EM_DASH_RE = re.compile(r"(?:\u2014|(?<!-)---(?!-))")
_LATEX_CMD_TOKEN_RE = re.compile(r"\\[A-Za-z@]+\*?")
_PROSE_WORD_RE = re.compile(r"(?<![\\A-Za-z0-9_])[A-Za-z]{2,}(?:['’][A-Za-z]+)?(?![A-Za-z0-9_])")
_HEADING_BOUNDARY_RE = re.compile(
    r"(?:\n\s*\n|\\(?:part|chapter|section|subsection|subsubsection|paragraph)\*?\{[^}\n]*\}|^[ \t]*#{1,6}[ \t]+[^\n]*)",
    re.MULTILINE,
)

# Deterministic lightweight English suffix stemmer for 15-word repetition check
_STEM_SUFFIXES: tuple[str, ...] = (
    "izations",
    "isations",
    "ization",
    "isation",
    "ational",
    "fulness",
    "ousness",
    "iveness",
    "ements",
    "ically",
    "ations",
    "itions",
    "ments",
    "ities",
    "ation",
    "ition",
    "ingly",
    "edly",
    "fully",
    "ously",
    "ively",
    "ment",
    "ness",
    "less",
    "able",
    "ible",
    "tion",
    "sion",
    "ally",
    "ical",
    "izes",
    "ises",
    "ized",
    "ised",
    "izing",
    "ising",
    "ing",
    "ity",
    "ive",
    "ous",
    "ful",
    "ize",
    "ise",
    "ate",
    "al",
    "ic",
    "er",
    "es",
    "ed",
    "ly",
    "s",
)


def _rough_stem(word: str) -> str:
    """Return a conservative deterministic root stem (minimum length 5)."""
    w = word.lower().strip("'’")
    if len(w) <= 5:
        return w
    for sfx in _STEM_SUFFIXES:
        if w.endswith(sfx) and len(w) - len(sfx) >= 5:
            stem = w[: -len(sfx)]
            # Collapse trailing doubled consonant (e.g., "runn" -> "run" if >=5)
            if len(stem) >= 6 and stem[-1] == stem[-2]:
                stem = stem[:-1]
            return stem
    return w


def _count_prose_words(masked_text: str) -> int:
    """Count readable prose words in masked text (excluding LaTeX command tokens)."""
    no_cmds = _LATEX_CMD_TOKEN_RE.sub(" ", masked_text)
    return len(_PROSE_WORD_RE.findall(no_cmds))


def _spans_overlap(a: tuple[int, int], b: tuple[int, int]) -> bool:
    return a[0] < b[1] and b[0] < a[1]


# ---------------- Core Scanner ----------------


def audit_aiisms(
    text: str,
    filename: str = "manuscript.tex",
    *,
    max_em_dashes_per_1k_words: float = 4.0,
    allowlist: set[str] | None = None,
    max_density: float | None = None,
    strict: bool = False,
    page_offsets: Sequence[tuple[int, int]] | None = None,
) -> AiismAuditResult:
    """Run deterministic, read-only AI-ism & synthetic-prose diagnostics on ``text``.

    Parameters
    ----------
    text:
        Raw ``.tex``, ``.md``, or extracted prose text.
    filename:
        Label reported in ``file:line:col`` diagnostics.
    max_em_dashes_per_1k_words:
        Maximum allowed em-dash (``---`` or ``—``) density per 1,000 prose words.
    allowlist:
        Optional user-supplied set of domain terms to ignore (case-insensitive).
    max_density:
        Optional maximum total AI-isms per 1,000 words before ``passed`` becomes ``False``.
    strict:
        If ``True``, any ``WARN`` finding causes ``passed`` to be ``False``.
    page_offsets:
        Optional sorted sequence of ``(char_offset, page_number)`` pairs for PDF page mapping.
    """
    normalized_allow: set[str] = set(SCIENTIFIC_DOMAIN_ALLOWLIST)
    if allowlist:
        for item in allowlist:
            cleaned = item.strip().lower()
            if cleaned:
                normalized_allow.add(cleaned)
                normalized_allow.add(_rough_stem(cleaned))

    suppressed_lines = _find_suppressed_lines(text)
    is_md = Path(filename).suffix.lower() in {".md", ".markdown", ".mdx", ".txt"} if filename else False
    masked = mask_latex_and_markdown(text, is_markdown=is_md)
    line_starts = _build_line_starts(text)
    word_count = _count_prose_words(masked)

    page_starts: list[int] = [p[0] for p in page_offsets] if page_offsets else []

    def _page_for_offset(offset: int) -> int | None:
        if not page_offsets:
            return None
        idx = bisect.bisect_right(page_starts, offset) - 1
        if idx < 0:
            return page_offsets[0][1]
        return page_offsets[idx][1]

    findings: list[AiismFinding] = []
    claimed_spans: list[tuple[int, int]] = []

    def _add_finding(
        start: int,
        end: int,
        *,
        code: str,
        severity: str,
        category: str,
        snippet: str,
        rule: str,
        claim_span: tuple[int, int] | None = None,
    ) -> None:
        line, col = _offset_to_line_col(line_starts, start)
        if line in suppressed_lines:
            return
        if claim_span is not None:
            claimed_spans.append(claim_span)
        findings.append(
            AiismFinding(
                file=filename,
                line=line,
                col=col,
                code=code,
                severity=severity,
                category=category,
                snippet=snippet.strip(),
                rule=rule,
                page=_page_for_offset(start),
            )
        )

    # Category 3 (first, so trailing participial verbs like `, underscoring ...` claim their verb
    # span and don't double-fire as bare lexical hits at the exact same token).
    for m in _PARTICIPIAL_RE.finditer(masked):
        raw_snip = text[m.start() : m.end()].strip()
        _add_finding(
            m.start(),
            m.end(),
            code=CODE_PARTICIPIAL,
            severity="WARN",
            category="participial",
            snippet=raw_snip,
            rule="Trailing participial (-ing) summary clause tacked onto sentence end",
            claim_span=(m.start("verb"), m.end("verb")),
        )

    # Category 4: Generic zoom-out openers & throat-clearing transitions
    for rule_desc, pat in _OPENER_PATTERNS:
        for m in pat.finditer(masked):
            # Advance start past leading whitespace so line:col points to first character of opener
            matched_str = m.group(0)
            lead_ws = len(matched_str) - len(matched_str.lstrip(" \t"))
            s_idx = m.start() + lead_ws
            e_idx = m.end()
            raw_snip = text[s_idx:e_idx].strip()
            _add_finding(
                s_idx,
                e_idx,
                code=CODE_OPENER,
                severity="WARN",
                category="opener",
                snippet=raw_snip,
                rule=rule_desc,
                claim_span=(s_idx, e_idx),
            )

    # Category 2: Binary rhetorical crutches
    binary_spans: list[tuple[int, int]] = []
    for rule_desc, pat in _BINARY_PATTERNS:
        for m in pat.finditer(masked):
            span = (m.start(), m.end())
            if any(_spans_overlap(span, prev) for prev in binary_spans):
                continue
            binary_spans.append(span)
            raw_snip = text[m.start() : m.end()].strip()
            _add_finding(
                m.start(),
                m.end(),
                code=CODE_BINARY,
                severity="WARN",
                category="binary",
                snippet=raw_snip,
                rule=rule_desc,
            )

    # Category 1: Stock LLM lexical buzzwords & hollow intensifiers
    for lemma, pat in _LEXICAL_PATTERNS:
        if lemma in normalized_allow or _rough_stem(lemma) in normalized_allow:
            continue
        for m in pat.finditer(masked):
            token_lc = m.group(0).lower()
            if token_lc in normalized_allow or _rough_stem(token_lc) in normalized_allow:
                continue
            span = (m.start(), m.end())
            if any(_spans_overlap(span, cs) for cs in claimed_spans):
                continue
            raw_snip = text[m.start() : m.end()]
            _add_finding(
                m.start(),
                m.end(),
                code=CODE_LEXICAL,
                severity="WARN",
                category="lexical",
                snippet=raw_snip,
                rule=f"Stock LLM vocabulary / hollow intensifier ('{lemma}')",
            )

    # Category 5A: Em-dash cadence density (`---` / `—`)
    em_matches = [
        m
        for m in _EM_DASH_RE.finditer(masked)
        if _offset_to_line_col(line_starts, m.start())[0] not in suppressed_lines
    ]
    em_dash_count = len(em_matches)
    em_dashes_per_1k = (
        round((em_dash_count / word_count) * 1000.0, 2) if word_count > 0 else 0.0
    )
    if word_count > 0 and em_dash_count > 0 and em_dashes_per_1k > max_em_dashes_per_1k_words:
        # Report at the first em-dash (or the first one exceeding the budget for long docs)
        allowed_int = int((max_em_dashes_per_1k_words * word_count) // 1000)
        target_m = em_matches[min(allowed_int, len(em_matches) - 1)]
        ctx_start = max(0, target_m.start() - 25)
        ctx_end = min(len(text), target_m.end() + 25)
        snippet = text[ctx_start:ctx_end].replace("\n", " ").strip()
        sev = "WARN" if em_dash_count >= 2 else "INFO"
        _add_finding(
            target_m.start(),
            target_m.end(),
            code=CODE_CADENCE,
            severity=sev,
            category="cadence",
            snippet=snippet,
            rule=(
                f"Excessive em-dash density ({em_dash_count} in {word_count} words = "
                f"{em_dashes_per_1k:.1f}/1k words > {max_em_dashes_per_1k_words:.1f}/1k limit)"
            ),
        )

    # Category 5B: Same-root content-word repetition within a 15-word prose window
    # Mask LaTeX command names in a copy so `\section` / `\emph` are not counted as prose words.
    cmd_masked_chars = list(masked)
    for cm in _LATEX_CMD_TOKEN_RE.finditer(masked):
        _mask_span(cmd_masked_chars, cm.start(), cm.end())
    cmd_masked = "".join(cmd_masked_chars)

    # Split into paragraph/heading segments so headings never collide with first body sentence.
    seg_boundaries: list[tuple[int, int]] = []
    cursor = 0
    for bm in _HEADING_BOUNDARY_RE.finditer(masked):
        if bm.start() > cursor:
            seg_boundaries.append((cursor, bm.start()))
        cursor = bm.end()
    if cursor < len(masked):
        seg_boundaries.append((cursor, len(masked)))

    for seg_start, seg_end in seg_boundaries:
        seg_text = cmd_masked[seg_start:seg_end]
        # List of (word_index_in_segment, abs_start, abs_end, raw_word, stem)
        last_seen: dict[str, tuple[int, str]] = {}
        flagged_until: dict[str, int] = {}
        word_idx = 0
        for wm in _PROSE_WORD_RE.finditer(seg_text):
            abs_start = seg_start + wm.start()
            abs_end = seg_start + wm.end()
            raw_word = text[abs_start:abs_end]
            word_lc = raw_word.lower()
            cur_idx = word_idx
            word_idx += 1

            # Skip hyphen-prefixed math-bound compounds (e.g., `$f$-coverage` -> `   -coverage`)
            if abs_start > 0 and masked[abs_start - 1] == "-":
                continue
            # Skip short words (< 5 chars), all-caps acronyms, stopwords, and domain allowlist
            if (
                len(word_lc) < 5
                or raw_word.isupper()
                or word_lc in _STOPWORDS
                or word_lc in normalized_allow
            ):
                continue

            stem = _rough_stem(word_lc)
            if len(stem) < 5 or stem in normalized_allow or stem in _STOPWORDS:
                continue

            prev = last_seen.get(stem)
            if prev is not None:
                prev_idx, prev_word = prev
                dist = cur_idx - prev_idx
                if 1 <= dist <= 15 and cur_idx > flagged_until.get(stem, -1):
                    _add_finding(
                        abs_start,
                        abs_end,
                        code=CODE_CADENCE,
                        severity="INFO",
                        category="cadence",
                        snippet=f"{prev_word} ... {raw_word}",
                        rule=(
                            f"Same-root word repetition ('{prev_word}' / '{raw_word}') "
                            f"within {dist} words (<= 15-word prose window)"
                        ),
                    )
                    flagged_until[stem] = cur_idx + 15
            last_seen[stem] = (cur_idx, raw_word)

    # Sort deterministically by (file, line, col, code)
    findings.sort(key=lambda f: (f.file, f.line, f.col, f.code))

    counts_by_category: dict[str, int] = {cat: 0 for cat in ALL_AIISM_CATEGORIES}
    for f in findings:
        counts_by_category[f.category] = counts_by_category.get(f.category, 0) + 1

    aiisms_per_1k = (
        round((len(findings) / word_count) * 1000.0, 2) if word_count > 0 else 0.0
    )

    error_count = sum(1 for f in findings if f.severity == "ERROR")
    warning_count = sum(1 for f in findings if f.severity == "WARN")

    passed = error_count == 0
    if strict and warning_count > 0:
        passed = False
    if max_density is not None and word_count > 0 and aiisms_per_1k > max_density:
        passed = False

    return AiismAuditResult(
        findings=tuple(findings),
        counts_by_category=counts_by_category,
        word_count=word_count,
        aiisms_per_1k_words=aiisms_per_1k,
        passed=passed,
        em_dash_count=em_dash_count,
        em_dashes_per_1k_words=em_dashes_per_1k,
        max_em_dashes_per_1k_words=max_em_dashes_per_1k_words,
        max_density=max_density,
        strict=strict,
    )


def merge_aiism_results(
    results: Iterable[AiismAuditResult],
    *,
    max_em_dashes_per_1k_words: float = 4.0,
    max_density: float | None = None,
    strict: bool = False,
) -> AiismAuditResult:
    """Aggregate per-file ``AiismAuditResult`` objects into a single project-wide result."""
    all_findings: list[AiismFinding] = []
    em_dash_candidates: list[AiismFinding] = []
    total_words = 0
    total_em_dashes = 0
    counts_by_category: dict[str, int] = {cat: 0 for cat in ALL_AIISM_CATEGORIES}

    for res in results:
        total_words += res.word_count
        total_em_dashes += res.em_dash_count
        for cat, cnt in res.counts_by_category.items():
            counts_by_category[cat] = counts_by_category.get(cat, 0) + cnt
        for f in res.findings:
            if f.code == CODE_CADENCE and "em-dash density" in f.rule.lower():
                em_dash_candidates.append(f)
                counts_by_category[f.category] = max(0, counts_by_category.get(f.category, 0) - 1)
            else:
                all_findings.append(f)

    em_dashes_per_1k = (
        round((total_em_dashes / total_words) * 1000.0, 2) if total_words > 0 else 0.0
    )
    if total_words > 0 and total_em_dashes > 0 and em_dashes_per_1k > max_em_dashes_per_1k_words:
        sev = "WARN" if total_em_dashes >= 2 else "INFO"
        rule = (
            f"Excessive em-dash density ({total_em_dashes} in {total_words} words = "
            f"{em_dashes_per_1k:.1f}/1k words > {max_em_dashes_per_1k_words:.1f}/1k limit)"
        )
        if em_dash_candidates:
            ref = min(em_dash_candidates, key=lambda f: (f.file, f.line, f.col))
            all_findings.append(
                AiismFinding(
                    file=ref.file,
                    line=ref.line,
                    col=ref.col,
                    code=CODE_CADENCE,
                    severity=sev,
                    category="cadence",
                    snippet=ref.snippet,
                    rule=rule,
                )
            )
        else:
            all_findings.append(
                AiismFinding(
                    file="<project>",
                    line=1,
                    col=1,
                    code=CODE_CADENCE,
                    severity=sev,
                    category="cadence",
                    snippet=f"{total_em_dashes} em-dashes across {total_words} words",
                    rule=rule,
                )
            )
        counts_by_category["cadence"] = counts_by_category.get("cadence", 0) + 1

    all_findings.sort(key=lambda f: (f.file, f.line, f.col, f.code))
    aiisms_per_1k = (
        round((len(all_findings) / total_words) * 1000.0, 2) if total_words > 0 else 0.0
    )

    error_count = sum(1 for f in all_findings if f.severity == "ERROR")
    warning_count = sum(1 for f in all_findings if f.severity == "WARN")
    passed = error_count == 0
    if strict and warning_count > 0:
        passed = False
    if max_density is not None and total_words > 0 and aiisms_per_1k > max_density:
        passed = False

    return AiismAuditResult(
        findings=tuple(all_findings),
        counts_by_category=counts_by_category,
        word_count=total_words,
        aiisms_per_1k_words=aiisms_per_1k,
        passed=passed,
        em_dash_count=total_em_dashes,
        em_dashes_per_1k_words=em_dashes_per_1k,
        max_em_dashes_per_1k_words=max_em_dashes_per_1k_words,
        max_density=max_density,
        strict=strict,
    )
