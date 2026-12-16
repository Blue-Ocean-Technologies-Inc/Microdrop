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


def _esc(value):
    return html.escape(str(value if value is not None else ""))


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


def format_summary_html(
    raw, *, channel_label="", status_text="", version="", stylesheet=""
):
    """Render human-readable package details (name, version, channel, status,
    size, release date, dependencies) without technical hashes or raw URLs."""
    name = raw.get("name", "") or ""
    ver = version or str(raw.get("version", ""))
    meta_parts = [p for p in (f"Version {ver}" if ver else "", channel_label) if p]
    meta_html = (
        f"<p class='meta'>{_esc(' · '.join(meta_parts))}</p>" if meta_parts else ""
    )
    status_html = f"<p class='status'>{_esc(status_text)}</p>" if status_text else ""

    rows = []
    size_str = format_size(raw.get("size"))

    if size_str:
        rows.append(("Download size", _esc(size_str)))

    ts_str = format_timestamp(raw.get("timestamp"))

    if ts_str:
        rows.append(("Published", _esc(ts_str)))

    table_html = ""

    if rows:
        row_html = "".join(
            f"<tr><th>{label}</th><td>{value}</td></tr>" for label, value in rows
        )
        table_html = f"<table>{row_html}</table>"

    depends = raw.get("depends") or []
    deps_html = ""

    if depends:
        items = "".join(f"<li>{_esc(dep)}</li>" for dep in depends)
        deps_html = f"<h3>Dependencies</h3><ul class='deps'>{items}</ul>"

    css_text = stylesheet or DEFAULT_DETAILS_CSS

    return (
        f"<!DOCTYPE html><html><head><meta charset='utf-8'>"
        f"<style>{css_text}</style></head><body>"
        f"<h2>{_esc(name)}</h2>{meta_html}{status_html}{table_html}{deps_html}"
        f"</body></html>"
    )


def _metadata_table_html(raw):
    """Build the inner ``<table>`` HTML for technical package metadata."""
    fn = raw.get("fn", "") or ""
    url = raw.get("url", "") or ""
    url_html = f'<a href="{_esc(url)}">{_esc(url)}</a>' if url else ""
    rows = [
        ("Build", _esc(raw.get("build", ""))),
        ("Subdir", _esc(raw.get("subdir", ""))),
        ("NoArch", _esc(raw.get("noarch", "") or "")),
        ("File Name", _esc(fn)),
        ("MD5", _esc(raw.get("md5", ""))),
        ("SHA256", _esc(raw.get("sha256", ""))),
        ("URL", url_html),
    ]
    row_html = "".join(
        f"<tr><th>{label}</th><td class='mono'>{value}</td></tr>"
        for label, value in rows
        if value
    )

    return f"<table>{row_html}</table>"


def format_metadata_html(raw, *, stylesheet=""):
    """Render technical package metadata (build id, subdir, noarch, filename,
    hashes, clickable raw URL) for the collapsed Package metadata section."""
    css_text = stylesheet or DEFAULT_DETAILS_CSS

    return (
        f"<!DOCTYPE html><html><head><meta charset='utf-8'>"
        f"<style>{css_text}</style></head><body>"
        f"{_metadata_table_html(raw)}"
        f"</body></html>"
    )


def format_combined_details_html(
    raw,
    *,
    channel_label="",
    status_text="",
    version="",
    include_metadata=False,
    stylesheet="",
):
    """Render package summary and (when expanded) technical metadata in one
    HTML document so the details pane has a single scroll region."""
    summary_doc = format_summary_html(
        raw,
        channel_label=channel_label,
        status_text=status_text,
        version=version,
        stylesheet=stylesheet,
    )

    if not include_metadata:
        return summary_doc

    metadata_block = f"<h3>Package metadata</h3>{_metadata_table_html(raw)}"

    return summary_doc.replace("</body></html>", f"{metadata_block}</body></html>")


def format_details_html(raw, *, stylesheet=""):
    """Render a package's full metadata as a single HTML document."""
    fn = raw.get("fn", "") or ""
    header = (
        fn[: -len(".conda")] if fn.endswith(".conda") else (raw.get("name", "") or "")
    )
    url = raw.get("url", "") or ""
    url_html = f'<a href="{_esc(url)}">{_esc(url)}</a>' if url else ""
    rows = [
        ("Name", _esc(raw.get("name", ""))),
        ("Version", _esc(raw.get("version", ""))),
        ("Build", _esc(raw.get("build", ""))),
        ("Size", _esc(format_size(raw.get("size")))),
        ("Timestamp", _esc(format_timestamp(raw.get("timestamp")))),
        ("Subdir", _esc(raw.get("subdir", ""))),
        ("NoArch", _esc(raw.get("noarch", "") or "")),
        ("File Name", _esc(fn)),
        ("URL", url_html),
        ("MD5", _esc(raw.get("md5", ""))),
        ("SHA256", _esc(raw.get("sha256", ""))),
    ]
    row_html = "".join(
        f"<tr><th>{label}</th><td>{value}</td></tr>" for label, value in rows
    )
    depends = raw.get("depends") or []
    deps_html = ""

    if depends:
        items = "".join(f"<li>{_esc(dep)}</li>" for dep in depends)
        deps_html = f"<h3>Dependencies</h3><ul class='deps'>{items}</ul>"

    css_text = stylesheet or DEFAULT_DETAILS_CSS

    return (
        f"<!DOCTYPE html><html><head><meta charset='utf-8'>"
        f"<style>{css_text}</style></head><body>"
        f"<h2>{_esc(header)}</h2><table>{row_html}</table>{deps_html}"
        f"</body></html>"
    )
