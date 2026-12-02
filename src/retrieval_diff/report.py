"""Portable reports with no third-party assets or outbound requests."""

from __future__ import annotations

import html
import json
import re
from collections.abc import Sequence
from importlib.resources import files
from urllib.parse import urlsplit


def html_report(report: dict, *, navigation: Sequence[tuple[str, str]] = ()) -> str:
    # JSON lives in a non-executable script element. '<' must be escaped even
    # there: HTML parsers otherwise recognize user-supplied </script> sequences.
    payload = json.dumps(report, ensure_ascii=True, allow_nan=False).replace("<", "\\u003c")
    template = files("retrieval_diff").joinpath("report.html").read_text(encoding="utf-8")
    links = []
    for label, href in navigation:
        parsed = urlsplit(href)
        if (
            parsed.scheme not in ("", "https")
            or (parsed.netloc and not parsed.scheme)
            or "\\" in href
            or any(ord(c) < 32 for c in href)
            or href != href.strip()
            or (parsed.scheme == "https" and not parsed.netloc)
        ):
            raise ValueError("Navigation URLs must be relative paths or absolute HTTPS URLs")
        links.append(f'<a href="{html.escape(href, quote=True)}">{html.escape(label)}</a>')
    nav = (
        (
            '<nav class="report-navigation" aria-label="Report navigation">'
            + "".join(links)
            + "</nav>"
        )
        if links
        else ""
    )
    return re.sub(
        r"__REPORT_DATA__|__REPORT_NAV__",
        lambda match: payload if match[0] == "__REPORT_DATA__" else nav,
        template,
    )


def gate_label(summary: dict) -> str:
    if summary["gate"] == "pass" and summary["labeled"] < summary["queries"]:
        return "PARTIAL PASS"
    return summary["gate"].upper()


def markdown_report(report: dict) -> str:
    def cell(value: str) -> str:
        # Raw HTML is escaped for Markdown viewers that allow it.
        import html

        return html.escape(value).replace("|", "\\|").replace("\n", " ").replace("\r", " ")

    def metric(values: dict | None, name: str) -> str:
        return f"{values[name]:.3f}" if values is not None else "unlabeled"

    def row(cells: list[str]) -> str:
        return "| " + " | ".join(cells) + " |"

    s = report["summary"]
    mrr_limit = report["policy"]["max_mrr_drop"]
    lines = [
        "# Retrieval Diff",
        "",
        f"Gate: **{gate_label(s)}**",
        "",
        f"{s['queries']} queries · {s['labeled']} labeled · {s['regressed']} regressed",
        "",
    ]
    headings = ["Query", "Status", "Recall before", "Recall after", "Lost sources"]
    alignment = ["---", "---", "---:", "---:", "---"]
    if mrr_limit is not None:
        lines.extend([f"Maximum per-query reciprocal-rank drop: {mrr_limit}", ""])
        headings.extend(["Reciprocal rank before", "Reciprocal rank after", "Violations"])
        alignment.extend(["---:", "---:", "---"])
    lines.extend([row(headings), row(alignment)])

    for q in report["queries"]:
        bm, cm = q["baseline_metrics"], q["candidate_metrics"]
        cells = [
            cell(q["query_id"]),
            q["status"],
            metric(bm, "document_recall"),
            metric(cm, "document_recall"),
            cell(", ".join(q["lost_documents"])),
        ]
        if mrr_limit is not None:
            violations = ", ".join(q["violations"]) or "none"
            cells.extend(
                [
                    metric(bm, "reciprocal_rank"),
                    metric(cm, "reciprocal_rank"),
                    violations if bm is not None else "unlabeled",
                ]
            )
        lines.append(row(cells))
    lines.extend(["", "## Interpretation", ""] + [f"- {w}" for w in report["warnings"]])
    return "\n".join(lines) + "\n"
