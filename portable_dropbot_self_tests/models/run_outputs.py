# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""What a run produced on the frontend: the shared results, report and
figures; plus the last board diagnostics read, shown after the report and
saved with it."""

# Standard library imports.
import re

# Enthought library imports.
from traits.api import Bool, List, Property, Str, Tuple

# Microdrop package imports.
from self_test_hub.models.run_outputs import BaseSelfTestRunOutputs

# Local imports.
from .consts import MARKDOWN_REPORT_SUFFIXES
from .plot_model import SelfTestPlot
from .self_test_provider import PortableSelfTestProvider


class SelfTestRunOutputs(BaseSelfTestRunOutputs):
    """The run outputs with the signal board's diagnostics."""

    #: The last board diagnostics read, as a Markdown report section.
    diagnostics_markdown = Str()

    #: A diagnostics read is in flight: its placeholder section is not saved.
    diagnostics_reading = Bool(False)

    #: The completed diagnostics section, retained during a subsequent read.
    _archived_diagnostics = Str()

    #: Result names and nested keys changed by a save to flash.
    _saved_flags = List(Tuple(Str, List(Str)))

    #: What the report view shows: the report, then the diagnostics.
    display_markdown = Property(Str, observe="report_markdown, diagnostics_markdown")

    def _provider_default(self):
        return PortableSelfTestProvider()

    def _get_display_markdown(self):
        parts = (self.report_markdown, self.diagnostics_markdown)

        return "\n\n".join(part for part in parts if part)

    def clear(self):
        super().clear()

        self.diagnostics_markdown = ""
        self.diagnostics_reading = False
        self._archived_diagnostics = ""
        self._saved_flags = []

    def show_diagnostics(self, diag_info):
        """Render a SelfTestDiagInfo as the diagnostics section; None marks
        a read in flight."""
        lines = ["# Board diagnostics #", ""]

        if diag_info is None:
            lines.append("Reading the signal board's DIAG_INFO...")

        elif diag_info.error:
            lines.append(f" - **Not read**: {diag_info.error}")

        else:
            if diag_info.stalled_sources:
                stalled = ", ".join(diag_info.stalled_sources)
                lines += [f" - **STALLED** (IWDG reset pending): {stalled}", ""]

            lines += ["```", diag_info.text, "```"]

        self.diagnostics_reading = diag_info is None
        self.diagnostics_markdown = "\n".join(lines)

        if diag_info is not None:
            self._archived_diagnostics = self.diagnostics_markdown
            self.amended = True

    def mark_saved(self, name, *keys):
        """Set the nested flag ``keys`` of result ``name`` to True (a part
        the backend has since saved to flash) and regenerate the report."""
        if self._set_saved_flag(name, keys):
            self._saved_flags.append((name, list(keys)))
            self._regenerate_report()
            self.amended = True

    def _set_saved_flag(self, name, keys):
        target = self.results.get(name)

        for key in keys[:-1]:
            target = target.get(key) if isinstance(target, dict) else None

        if not keys or not isinstance(target, dict) or target.get(keys[-1]) is True:
            return False

        target[keys[-1]] = True

        return True

    def archive_state(self):
        return {
            "diagnostics_markdown": self._archived_diagnostics,
            "saved_flags": [
                {"name": name, "keys": list(keys)} for name, keys in self._saved_flags
            ],
        }

    def restore_archive_state(self, state):
        self._archived_diagnostics = state.get("diagnostics_markdown", "")
        self.diagnostics_markdown = self._archived_diagnostics
        self._saved_flags = []

        for flag in state.get("saved_flags", []):
            name, keys = flag["name"], flag["keys"]

            if self._set_saved_flag(name, keys):
                self._saved_flags.append((name, keys))

        if self._saved_flags:
            self._regenerate_report()

    def _make_plot(self, name, title):
        return SelfTestPlot(provider=self.provider, name=name, title=title)

    def _append_to_report(self, path):
        """Add the last completed diagnostics read to a saved report, one
        heading level under its title like each test: a Markdown section at
        the end, or an HTML section before ``</body>`` (where the vendor's
        ``append_raw_data_links`` puts its section)."""
        # Imported here: the vendor module loads its service module on import.
        from dropbot_portable import self_test

        if self.diagnostics_reading or not self.diagnostics_markdown:
            return

        section = self_test._demote(self.diagnostics_markdown)
        text = path.read_text(encoding="utf-8")

        if path.suffix.lower() in MARKDOWN_REPORT_SUFFIXES:
            text = f"{text.rstrip()}\n\n---\n\n{section}\n"

        else:
            # The vendor renderer escapes the fenced DIAG_INFO text in a <pre>.
            html_section = (
                '<hr>\n<section id="board-diagnostics">\n'
                f"{self_test._markdown_to_html(section)}\n</section>\n"
            )
            body_end = re.search(r"</body>", text, re.IGNORECASE)

            if body_end is None:
                text += html_section

            else:
                text = (
                    text[: body_end.start()] + html_section + text[body_end.start() :]
                )

        path.write_text(text, encoding="utf-8")
