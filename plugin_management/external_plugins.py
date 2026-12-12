# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The plugins a user installed into the launcher workspace through Manage
Plugins, and how an environment update re-adds them, each from the channel
it was installed from."""

# Standard library imports.
import tomllib
from pathlib import Path

# Enthought library imports.
from traits.api import HasTraits, provides

# Microdrop utils imports.
from microdrop_utils.environment_update import (
    EnvironmentUpdateError,
    ExternalPlugin,
    IExternalPluginsProvider,
)

# Local imports.
from . import channels, package_installer
from .consts import PLUGIN_CHANNEL_URL


def _pixi_manifest(workspace):
    """The pixi tables of the workspace manifest: all of ``pixi.toml``, or
    ``[tool.pixi]`` of ``pyproject.toml``. Raises InstallError when the
    manifest cannot be read."""
    workspace = Path(workspace)
    pixi_toml = workspace / "pixi.toml"

    try:
        if pixi_toml.exists():
            return tomllib.loads(pixi_toml.read_text(encoding="utf-8"))

        pyproject = tomllib.loads(
            (workspace / "pyproject.toml").read_text(encoding="utf-8")
        )
    except (OSError, tomllib.TOMLDecodeError) as e:
        raise package_installer.InstallError(
            f"could not read the pixi manifest in {workspace}: {e}"
        ) from e

    return pyproject.get("tool", {}).get("pixi", {})


def declared_dependencies(workspace=package_installer.WORKSPACE_DIR):
    """{name: spec} of the workspace manifest's top-level conda dependencies
    — the table a plain `pixi add` writes to, so the record of every plugin
    installed from the channel. Raises InstallError when the manifest
    cannot be read."""
    return _pixi_manifest(workspace).get("dependencies", {})


def workspace_channel_urls(workspace=package_installer.WORKSPACE_DIR):
    """The normalised channels the workspace manifest lists, in order — the
    list `pixi workspace channel add` writes to. Raises InstallError when the
    manifest cannot be read."""
    manifest = _pixi_manifest(workspace)
    workspace_table = manifest.get("workspace") or manifest.get("project") or {}
    urls = []

    for entry in workspace_table.get("channels", []):
        url = entry.get("channel", "") if isinstance(entry, dict) else entry

        if url:
            urls.append(channels.normalize_channel_url(str(url)))

    return urls


def _pinned_version(spec):
    """The version an install pinned (``==<version>``, as
    ``install_from_channel`` records it), or "" for a range."""
    if isinstance(spec, dict):
        spec = spec.get("version", "")

    spec = str(spec).strip()

    if spec.startswith("==") and "," not in spec:
        return spec[2:].strip()

    return ""


def installed_external_plugins(workspace=package_installer.WORKSPACE_DIR):
    """The ExternalPlugins installed into ``workspace``, in manifest order:
    installed plugin distributions (``installed_plugin_dists``) that the
    manifest's top-level dependencies declare, each with the channel it came
    from (``installed_package_channels``). Plugins the launcher ships in its
    own features are not external, so they are left out. Raises
    InstallError when the manifest or the environment cannot be read."""
    installed = {
        package_installer.normalize_package_name(name)
        for name in package_installer.installed_plugin_dists()
    }
    declared = [
        (name, spec)
        for name, spec in declared_dependencies(workspace).items()
        if package_installer.normalize_package_name(name) in installed
    ]

    if not declared:
        return []

    sources = package_installer.installed_package_channels(workspace)
    public_channel = channels.normalize_channel_url(PLUGIN_CHANNEL_URL)
    plugins = []

    for name, spec in declared:
        channel = sources.get(name, PLUGIN_CHANNEL_URL)
        plugins.append(
            ExternalPlugin(
                name=name,
                version=_pinned_version(spec),
                channel=channel,
                from_added_channel=channels.normalize_channel_url(channel)
                != public_channel,
            )
        )

    return plugins


@provides(IExternalPluginsProvider)
class ExternalPluginsProvider(HasTraits):
    """The plugins an environment update must re-add, and how — the same
    channel registration and ``pixi add`` an install from the channel runs."""

    def installed_external_plugins(self, workspace):
        """``installed_external_plugins``, failing as the interface says."""
        try:
            return installed_external_plugins(workspace)
        except package_installer.InstallError as e:
            raise EnvironmentUpdateError(
                f"Could not tell which plugins are installed: {e}"
            ) from e

    def reinstall_arguments(self, plugin):
        """Register the plugin's channel, then add it as it was installed."""
        return [
            package_installer.channel_add_arguments(plugin.channel),
            package_installer.add_arguments(
                plugin.name, plugin.version or None, plugin.channel
            ),
        ]
