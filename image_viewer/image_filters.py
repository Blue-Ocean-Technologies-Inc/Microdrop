# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Image name and embedded-metadata filtering for the image viewer: search
term matching shared with experiment search, embedded text-chunk extraction,
and key:value / numeric-comparison / plain-text metadata queries.
"""

# Standard library imports.
import json
import math
import operator
import re
from fnmatch import fnmatchcase

# Local imports.
from .consts import GLOB_WILDCARDS, METADATA_TERM_PATTERN, SEARCH_TERM_PATTERN
from .metadata import METADATA_DESCRIPTIONS_KEY, _field_text, presentable_name

#: A key:value term's key prefix before the first colon.
_METADATA_KEY_PREFIX = re.compile(r"^[A-Za-z_][A-Za-z0-9_.\-*?]*:")

#: A finite numeric literal (integer, decimal, optional sign, or scientific
#: notation; e.g. ``0``, ``-2.5``, ``.5``, ``1e4``).
_NUMERIC_VALUE_QUERY = re.compile(r"^[+-]?(?:\d+(?:\.\d+)?|\.\d+)(?:[eE][+-]?\d+)?$")

#: A single physical unit component (a unit symbol or 1–3 ASCII letters)
#: with an optional exponent (e.g. ``ms``, ``°C``, ``µs``, ``cm^2``, ``s⁻¹``).
_UNIT_COMPONENT = (
    r"(?:%|°[CFK]?|[µμ][A-Za-z]{0,2}|Ω|[A-Za-z]{1,3})"
    r"(?:\^[+-]?\d+|⁻?[⁰¹²³⁴⁵⁶⁷⁸⁹]+)?"
)

#: A number followed by a physical/percentage unit suffix (e.g. ``"2000 ms"``,
#: ``"100 %"``, ``"34599 Hz"``, ``"34.6 °C"``, ``"9.8 m/s^2"``, ``"5 s⁻¹"``),
#: excluding bare string identifiers (``"10.10"``) and prose (``"30 spots"``).
_QUANTITY_STRING_PATTERN = re.compile(
    rf"^\s*([+-]?(?:\d+(?:\.\d+)?|\.\d+)(?:[eE][+-]?\d+)?)"
    rf"(?:\s+{_UNIT_COMPONENT}(?:[/·]{_UNIT_COMPONENT})*|\s*(?:%|°[CFK]?))\s*$"
)

#: Comparison operators supported in numeric metadata queries.
_COMPARISON_OPS = {
    ">": operator.gt,
    ">=": operator.ge,
    "<": operator.lt,
    "<=": operator.le,
}

#: A direct numeric comparison term (e.g. ``exposure>=50000`` or ``blue>0``).
_DIRECT_COMPARISON_PATTERN = re.compile(
    r"^([A-Za-z_][A-Za-z0-9_.\-*?]*)(>=|<=|>|<)(.+)$"
)

#: A comparison operator and right-hand side inside an unquoted ``key:value``
#: value (e.g. ``>=50000`` in ``exposure:>=50000``).
_COMPARISON_VALUE_PATTERN = re.compile(r"^(>=|<=|>|<)(.+)$")

#: A key token (with optional trailing ``:``) that can lead a spaced comparison
#: (e.g. ``exposure`` or ``exposure:`` in ``exposure >= 2000``).
_COMPARISON_KEY_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_.\-*?]*:?$")

#: A key glued to a comparison operator before a spaced numeric RHS
#: (e.g. ``exposure>=`` or ``exposure:>=`` in ``exposure>= 2000``).
_COMPARISON_KEY_OP_PATTERN = re.compile(r"^([A-Za-z_][A-Za-z0-9_.\-*?]*):?(>=|<=|>|<)$")

#: Maximum nesting depth flattened when indexing JSON-object metadata chunks,
#: capping work and avoiding recursion on pathological payloads.
_MAX_METADATA_DEPTH = 16


def matches_search_term(name, term):
    """Whether ``name`` matches one search term, ignoring case.

    A ``/pattern/`` term is a regular expression searched in the name, a
    term with ``*``, ``?`` or ``[...]`` a glob over the whole name, and any
    other term a substring. A malformed pattern counts as its literal text,
    so a half-typed one filters instead of raising on every keystroke.
    """
    if len(term) > 2 and term[0] == term[-1] == "/":
        pattern = term[1:-1]

        try:
            return re.search(pattern, name, re.IGNORECASE) is not None
        except re.error:
            return pattern.casefold() in name.casefold()

    term, name = term.casefold(), name.casefold()

    if GLOB_WILDCARDS.intersection(term):
        return fnmatchcase(name, term)

    return term in name


def matches_name_filter(name, filter_text):
    """Whether ``name`` matches every term of ``filter_text`` (see
    :func:`matches_search_term`): terms are whitespace-separated, except
    that a ``/pattern/`` keeps its spaces. An empty filter matches every
    name."""
    terms = SEARCH_TERM_PATTERN.findall(filter_text)

    return all(matches_search_term(name, term) for term in terms)


def extract_metadata_entries(texts):
    """Extract immutable ``((candidate_keys...), value_text, numeric_value)``
    entries from an image's embedded text chunks (``metadata.read_png_text``
    — every Qt-readable format, not JPEG 2000).

    JSON-object chunks yield each field (skipping ``field_descriptions``,
    which are tooltips only) with its raw key, presentable display name and
    ``chunk.field`` path, plus flattened entries for nested objects up to
    :data:`_MAX_METADATA_DEPTH` levels; ``numeric_value`` preserves finite
    JSON numbers and number-with-unit quantity strings (e.g. ``"2000 ms"``,
    ``"34.6 °C"``) while leaving bare string identifiers uncoerced.
    Plain-text, invalid, or overly deep JSON chunks yield
    ``((key, presentable_name(key)), value, numeric_value)`` without
    affecting sibling chunks.
    """
    if not texts:
        return ()

    entries = []

    for chunk_key, chunk_value in texts.items():
        if not isinstance(chunk_value, str):
            chunk_value = _safe_field_text(chunk_value)

            if chunk_value is None:
                continue

        try:
            fields = json.loads(chunk_value)
        except (ValueError, TypeError, RecursionError):
            fields = None

        if not isinstance(fields, dict):
            numeric = _parse_number(chunk_value)

            if numeric is None:
                numeric = _parse_quantity_string(chunk_value)

            entries.append(
                (
                    _unique_keys(chunk_key, presentable_name(chunk_key)),
                    chunk_value,
                    numeric,
                )
            )
            continue

        for field, field_value in fields.items():
            if field == METADATA_DESCRIPTIONS_KEY:
                continue

            _append_json_entries(entries, chunk_key, field, field_value)

    return tuple(entries)


def _safe_field_text(value):
    """``_field_text(value)``, or None when ``value`` cannot be serialized
    (e.g. a deeply nested structure exceeding Python's recursion limit)."""
    try:
        return _field_text(value)
    except (ValueError, TypeError, RecursionError):
        return None


def _json_numeric_value(value):
    """Extract a finite float from a JSON number or quantity string, else
    None."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            numeric = float(value)
        except OverflowError:
            return None

        return numeric if math.isfinite(numeric) else None

    if isinstance(value, str):
        return _parse_quantity_string(value)

    return None


def _append_json_entries(entries, chunk_key, field_path, value):
    """Append the searchable entry for ``field_path`` and, when ``value`` is
    a nested dict, iteratively append its child entries up to
    :data:`_MAX_METADATA_DEPTH` levels deep."""
    stack = [(field_path, value, 0)]

    while stack:
        current_path, current_value, depth = stack.pop()
        text = _safe_field_text(current_value)

        if text is not None:
            leaf = current_path.rsplit(".", 1)[-1]
            keys = _unique_keys(
                current_path,
                leaf,
                presentable_name(leaf),
                f"{chunk_key}.{current_path}",
            )
            entries.append((keys, text, _json_numeric_value(current_value)))

        if isinstance(current_value, dict) and depth < _MAX_METADATA_DEPTH:
            children = [
                (f"{current_path}.{child_key}", child_value, depth + 1)
                for child_key, child_value in current_value.items()
            ]
            stack.extend(reversed(children))


def _unique_keys(*keys):
    """Deduplicate ``keys`` while preserving order and dropping empty ones."""
    seen = []

    for key in keys:
        if key and key not in seen:
            seen.append(key)

    return tuple(seen)


def _unquote(token):
    """Strip matching surrounding quotes from ``token``; return
    ``(text, was_quoted)``."""
    if len(token) >= 2 and token[0] == token[-1] and token[0] in ('"', "'"):
        return token[1:-1], True

    return token, False


def _parse_number(text):
    """Parse ``text`` as a finite float, or return None if it is not a finite
    numeric literal."""
    stripped = text.strip()

    if not _NUMERIC_VALUE_QUERY.fullmatch(stripped):
        return None

    value = float(stripped)

    return value if math.isfinite(value) else None


def _parse_quantity_string(text):
    """Parse a number-with-unit string (e.g. ``"2000 ms"``, ``"34.6 °C"``,
    ``"100%"``) as a finite float, or return None."""
    match = _QUANTITY_STRING_PATTERN.fullmatch(text)

    if not match:
        return None

    value = float(match.group(1))

    return value if math.isfinite(value) else None


def _parse_comparison_rhs(key_query, op, rhs):
    threshold = _parse_number(rhs)

    return ("cmp", key_query, op, threshold) if threshold is not None else None


def _match_spaced_comparison(tokens, index):
    """Merge a spaced comparison starting at ``tokens[index]`` into
    ``(("cmp", key, op, threshold), consumed)``, or return ``(None, 0)``."""
    token = tokens[index]
    remaining = len(tokens) - index

    if _COMPARISON_KEY_PATTERN.fullmatch(token):
        key_query = token.rstrip(":")

        if remaining >= 3 and tokens[index + 1] in _COMPARISON_OPS:
            if term := _parse_comparison_rhs(
                key_query, tokens[index + 1], tokens[index + 2]
            ):
                return term, 3

        if remaining >= 2 and (
            cmp_match := _COMPARISON_VALUE_PATTERN.match(tokens[index + 1])
        ):
            if term := _parse_comparison_rhs(key_query, *cmp_match.groups()):
                return term, 2

    if remaining >= 2 and (key_op_match := _COMPARISON_KEY_OP_PATTERN.fullmatch(token)):
        if term := _parse_comparison_rhs(*key_op_match.groups(), tokens[index + 1]):
            return term, 2

    return None, 0


def parse_metadata_query(query_text):
    """Parse ``query_text`` into a list of terms:

    - ``("text", value, is_quoted)`` for a plain-text term
    - ``("kv", key_query, value_query, is_quoted)`` for a ``key:value`` term
    - ``("cmp", key_query, op, threshold)`` for a numeric comparison
      (``key>=N``, ``key:>=N``, ``key >= N``, etc.)

    Terms are whitespace-separated, keeping spaces inside quoted strings and
    ``/regex/`` patterns.
    """
    if not query_text or not query_text.strip():
        return []

    tokens = METADATA_TERM_PATTERN.findall(query_text)
    terms = []
    index = 0

    while index < len(tokens):
        cmp_term, consumed = _match_spaced_comparison(tokens, index)

        if cmp_term is not None:
            terms.append(cmp_term)
            index += consumed
            continue

        raw = tokens[index]
        index += 1

        if _METADATA_KEY_PREFIX.match(raw):
            key_query, raw_value = raw.split(":", 1)
            value_query, is_quoted = _unquote(raw_value)

            if not is_quoted and (
                cmp_match := _COMPARISON_VALUE_PATTERN.match(value_query)
            ):
                if term := _parse_comparison_rhs(key_query, *cmp_match.groups()):
                    terms.append(term)
                    continue

            terms.append(("kv", key_query, value_query, is_quoted))
            continue

        if direct_match := _DIRECT_COMPARISON_PATTERN.match(raw):
            if term := _parse_comparison_rhs(*direct_match.groups()):
                terms.append(term)
                continue

        value_query, is_quoted = _unquote(raw)
        terms.append(("text", value_query, is_quoted))

    return terms


def _matches_value(text, query, is_quoted, exact_numeric=False, numeric_value=None):
    if is_quoted:
        return query.casefold() in text.casefold()

    if exact_numeric:
        parsed_query = _parse_number(query)

        if parsed_query is not None and numeric_value is not None:
            return numeric_value == parsed_query

    return matches_search_term(text, query)


def _matching_entries_for_key(entries, key_query):
    """Return entries matching ``key_query``.

    For non-glob queries, exact case-insensitive matches against any candidate
    key (raw name, leaf, presentable alias, or dotted path) take precedence
    over partial substring matches, falling back to partial matching when no
    entry matches exactly.
    """
    if not GLOB_WILDCARDS.intersection(key_query):
        key_query_cf = key_query.casefold()
        exact = [
            entry
            for entry in entries
            if any(key.casefold() == key_query_cf for key in entry[0])
        ]

        if exact:
            return exact

    return [
        entry
        for entry in entries
        if any(matches_search_term(key, key_query) for key in entry[0])
    ]


def _matches_numeric_bounds(entries, key_query, bounds):
    """Whether at least one numeric entry matching ``key_query`` satisfies
    every ``(op, threshold)`` bound in ``bounds``."""
    for _keys, _value, numeric_value in _matching_entries_for_key(entries, key_query):
        if numeric_value is None:
            continue

        if all(
            _COMPARISON_OPS[op](numeric_value, threshold) for op, threshold in bounds
        ):
            return True

    return False


def _matches_metadata_term(entries, term):
    kind = term[0]

    if kind == "cmp":
        _kind, key_query, op, threshold = term

        return _matches_numeric_bounds(entries, key_query, ((op, threshold),))

    if kind == "kv":
        _kind, key_query, value_query, is_quoted = term

        for _keys, value, numeric_value in _matching_entries_for_key(
            entries, key_query
        ):
            if not value_query or _matches_value(
                value,
                value_query,
                is_quoted,
                exact_numeric=True,
                numeric_value=numeric_value,
            ):
                return True

        return False

    _kind, value_query, is_quoted = term

    for keys, value, _numeric_value in entries:
        if _matches_value(value, value_query, is_quoted):
            return True

        if any(_matches_value(key, value_query, is_quoted) for key in keys):
            return True

        if is_quoted and any(
            _matches_value(f"{key}: {value}", value_query, True) for key in keys
        ):
            return True

    return False


def matches_metadata_terms(entries, terms):
    """Whether ``entries`` (from :func:`extract_metadata_entries`) matches
    every parsed term in ``terms``. An empty ``terms`` list matches every
    image, including ones without metadata."""
    if not terms:
        return True

    if not entries:
        return False

    cmp_groups = {}

    for term in terms:
        if term[0] == "cmp":
            _kind, key_query, op, threshold = term
            group = cmp_groups.setdefault(key_query.casefold(), (key_query, []))
            group[1].append((op, threshold))
            continue

        if not _matches_metadata_term(entries, term):
            return False

    return all(
        _matches_numeric_bounds(entries, key_query, bounds)
        for key_query, bounds in cmp_groups.values()
    )


def matches_metadata_filter(entries, filter_text):
    """Whether ``entries`` matches every term of ``filter_text``."""
    return matches_metadata_terms(entries, parse_metadata_query(filter_text))


def filter_image_groups_by_queries(
    image_groups,
    name_filter="",
    metadata_filter="",
    image_metadata=None,
):
    """Narrow ``image_groups`` to images matching ``name_filter`` (on
    ``path.name``) and ``metadata_filter`` (against ``image_metadata``).

    Sessions left empty drop out, and groups left without sessions drop out.
    Returns ``image_groups`` itself when both filters are empty.
    """
    name_terms = SEARCH_TERM_PATTERN.findall(name_filter)
    metadata_terms = parse_metadata_query(metadata_filter)

    if not name_terms and not metadata_terms:
        return image_groups

    metadata_by_path = image_metadata or {}
    narrowed = {}

    for group, sessions in image_groups.items():
        kept = []

        for session, paths in sessions:
            shown = [
                path
                for path in paths
                if (
                    not name_terms
                    or all(matches_search_term(path.name, term) for term in name_terms)
                )
                and (
                    not metadata_terms
                    or matches_metadata_terms(
                        metadata_by_path.get(path, ()), metadata_terms
                    )
                )
            ]

            if shown:
                kept.append((session, shown))

        if kept:
            narrowed[group] = kept

    return narrowed
