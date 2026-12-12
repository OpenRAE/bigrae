"""Compatibility re-export shim for :mod:`shared.contracts.runtime_plugin_binding`."""

from shared.contracts.runtime_plugin_binding import (
    RUNTIME_PLUGIN_PLANNING_SECONDS,
    GceDiskInterface,
    GceNicType,
    PluginTargetBindings,
    RuntimeApparatusPin,
    RuntimePin,
    RuntimePluginPin,
    RuntimePluginScope,
    RuntimeTargetImageProfile,
    parse_runtime_pin,
    runtime_plugin_requests,
)

__all__ = [
    "RUNTIME_PLUGIN_PLANNING_SECONDS",
    "GceDiskInterface",
    "GceNicType",
    "PluginTargetBindings",
    "RuntimeApparatusPin",
    "RuntimePin",
    "RuntimePluginPin",
    "RuntimePluginScope",
    "RuntimeTargetImageProfile",
    "parse_runtime_pin",
    "runtime_plugin_requests",
]
