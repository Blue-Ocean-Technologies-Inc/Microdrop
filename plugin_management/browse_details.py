# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Pure formatting helpers for Browse Plugins package details and version
sorting. Qt-free so models and tests can call them without a QApplication."""

# Standard library imports.
import html
import re
from datetime import datetime, timezone


def format_size(size):
    """Bytes -> binary KiB string (matching pixi), or '' if unknown."""
    if size is None:
        return ""

    return f"{size / 1024:.2f} KiB"


def format_timestamp(ms):
    """Milliseconds since epoch -> 'YYYY-MM-DD HH:MM:SS UTC', or '' if unknown."""
    if not ms:
        return ""

    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).strftime(
        "%Y-%m-%d %H:%M:%S UTC"
    )


def version_key(version):
    """Sort key for version strings: tuple of leading integers per dotted part."""
    parts = []

    for part in str(version).split("."):
        match = re.match(r"\d+", part)
        parts.append(int(match.group()) if match else 0)

    return tuple(parts)


# Fallback CSS when rendered without a Qt palette (e.g. Qt-free unit tests).
DEFAULT_DETAILS_CSS = (
    "body { font-family: sans-serif; font-size: 10pt; margin: 10px; }"
    " h2 { font-size: 11.5pt; margin: 0 0 6px; word-break: break-word; }"
    " h3 { font-size: 10.5pt; margin: 12px 0 4px; }"
    " table { border-collapse: collapse; width: 100%; }"
    " th { text-align: left; vertical-align: top; padding: 2px 12px 2px 0;"
    " font-weight: 600; white-space: nowrap; }"
    " td { vertical-align: top; padding: 2px 0; word-break: break-word; }"
    " ul.deps { margin: 4px 0; padding-left: 18px; }"
)


def format_details_html(raw, *, channel_label="", status_note="", stylesheet=""):
    """Render a package's human-readable details as themed HTML.

    Technical metadata (hashes, build id, filename, raw URL) is formatted
    separately by :func:`format_technical_metadata_html` for a collapsed
    TraitsUI group, though callers that only call ``format_details_html(raw)``
    still receive complete, escaped metadata when ``stylesheet`` is omitted.
    """

    def esc(value):
        return html.escape(str(value if value is not None else ""))

    fn = raw.get("fn", "") or ""
    header = (
        fn[: -len(".conda")] if fn.endswith(".conda") else (raw.get("name", "") or "")
    )
    url = raw.get("url", "") or ""
    url_html = f'<a href="{esc(url)}">{esc(url)}</a>' if url else ""
    rows = [
        ("Name", esc(raw.get("name", ""))),
        ("Version", esc(raw.get("version", ""))),
        ("Build", esc(raw.get("build", ""))),
        ("Size", esc(format_size(raw.get("size")))),
        ("Timestamp", esc(format_timestamp(raw.get("timestamp")))),
        ("Subdir", esc(raw.get("subdir", ""))),
        ("NoArch", esc(raw.get("noarch", "") or "")),
        ("File Name", esc(fn)),
        ("URL", url_html),
        ("MD5", esc(raw.get("md5", ""))),
        ("SHA256", esc(raw.get("sha256", ""))),
    ]
    row_html = "".join(
        f"<tr><th>{label}</th><td>{value}</td></tr>" for label, value in rows
    )
    depends = raw.get("depends") or []
    deps_html = ""

    if depends:
        items = "".join(f"<li>{esc(d)}</li>" for d in depends)
        deps_html = f"<h3>Dependencies</h3><ul class='deps'>{items}</ul>"

    css_text = stylesheet or DEFAULT_DETAILS_CSS
    subtitle_parts = [p for p in (channel_label, status_note) if p]
    subtitle_html = (
        f"<p class='meta'>{esc(' · '.join(subtitle_parts))}</p>"
        if subtitle_parts
        else ""
    )

    return (
        f"<!DOCTYPE html><html><head><meta charset='utf-8'>"
        f"<style>{css_text}</style></head><body>"
        f"<h2>{esc(header)}</h2>{subtitle_html}<table>{row_html}</table>{deps_html}"
        f"</body></html>"
    )
