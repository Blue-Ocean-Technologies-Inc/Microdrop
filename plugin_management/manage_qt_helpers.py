# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Pure Qt layout and confirmation-message helpers for ``ManagePluginsController``."""

# Enthought library imports.
from pyface.qt.QtWidgets import QPushButton, QSplitter, QWidget

# Microdrop package imports.
from microdrop_application.dialogs.pyface_wrapper import escape_html_multiline as _esc

# Local imports.
from .plugin_dependencies import normalize_package_name


def sync_details_tooltip(control, details_shown):
    """Update the details collapse button's tooltip and accessible name."""
    if control is None:
        return

    tip = "Hide details" if details_shown else "Show details"

    for button in control.findChildren(QPushButton):
        if button.toolTip() in ("Show details", "Hide details"):
            button.setToolTip(tip)
            button.setAccessibleName(tip)


def tighten_splitters(control, gap):
    """Shrink the Installed Packages HSplit divider and zero the pane inner
    margins so the collapse button sits flush with an even, minimal gap on
    both sides."""
    if control is None:
        return

    for splitter in control.findChildren(QSplitter):
        splitter.setHandleWidth(gap)

        for i in range(splitter.count()):
            pane = splitter.widget(i)

            for widget in [pane, *pane.findChildren(QWidget)]:
                layout = widget.layout()

                if layout is not None:
                    layout.setContentsMargins(0, 0, 0, 0)
                    layout.setSpacing(gap)


def dependency_labels(installed_plugins, dependencies):
    """Display labels for ``dependencies`` (``{pkg_name: version}``),
    falling back to the package name."""
    by_norm = {}

    for _, dep_label, dep_dist, _ in installed_plugins:
        by_norm.setdefault(normalize_package_name(dep_dist), []).append(dep_label)

    return [
        dep_label or pkg_name
        for pkg_name in dependencies
        for dep_label in by_norm.get(normalize_package_name(pkg_name), (pkg_name,))
    ]


def uninstall_with_deps_message(label, dep_labels):
    """Build the HTML prompt when uninstalling ``label`` affects dependencies."""
    items = "".join(f"<li>{_esc(dep)}</li>" for dep in dep_labels)

    return (
        f"Uninstalling <b>{_esc(label)}</b> will also remove the "
        f"following plugin(s) installed as its dependencies:"
        f"<ul>{items}</ul>"
        f"Choose whether to uninstall only <b>{_esc(label)}</b> "
        f"and keep the others, or uninstall all of them."
    )
