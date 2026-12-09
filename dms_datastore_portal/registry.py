"""Find the apps to show: entry points, the legacy plugin group, and a YAML file."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from importlib import metadata
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from .spec import AppSpec, normalise_path

APPS_GROUP = "dms_datastore_portal.apps"
# Plugins written for the old repoui host (e.g. dsm2ui) keep working through an adapter.
LEGACY_GROUP = "dms_datastore_ui.server_plugins"

_SPEC_FIELDS = {
    "title", "description", "path", "factory", "url", "tags", "icon", "order",
    "config", "extensions", "preload", "on_startup", "ready", "enabled", "stateless",
}


@dataclass
class PortalSettings:
    title: str = "DMS Datastore Apps"
    subtitle: str = "Applications built on the DWR Delta Modeling datastore."
    logo: Optional[str] = None


@dataclass
class Registry:
    settings: PortalSettings = field(default_factory=PortalSettings)
    specs: List[AppSpec] = field(default_factory=list)
    static_dirs: Dict[str, str] = field(default_factory=dict)

    def visible(self) -> List[AppSpec]:
        return sorted(
            (s for s in self.specs if s.enabled), key=lambda s: (s.order, s.title.lower())
        )

    def hosted(self) -> List[AppSpec]:
        return [s for s in self.visible() if s.hosted]


def load_config(config_path: Optional[str]) -> dict:
    """Read the portal YAML file (``{}`` when no file is given)."""
    if not config_path:
        return {}
    import yaml

    path = Path(config_path)
    with path.open("r", encoding="utf-8") as f:
        loaded = yaml.safe_load(f)
    if loaded is None:
        return {}
    if not isinstance(loaded, dict):
        raise ValueError(f"Portal config must be a mapping at top level: {path}")
    # Relative paths in the file (logo, static dirs) are relative to the file.
    loaded["_base_dir"] = str(path.resolve().parent)
    return loaded


def _entry_points(group: str):
    eps = metadata.entry_points()
    if hasattr(eps, "select"):
        return sorted(eps.select(group=group), key=lambda e: e.name)
    return sorted(eps.get(group, []), key=lambda e: e.name)


def _as_specs(obj: Any, source: str) -> List[AppSpec]:
    """Accept an ``AppSpec``, an iterable of them, or a function returning either."""
    if callable(obj) and not isinstance(obj, AppSpec):
        obj = obj()
    if isinstance(obj, AppSpec):
        items: Iterable = [obj]
    elif isinstance(obj, (list, tuple)):
        items = obj
    else:
        raise TypeError(f"expected AppSpec or a list of them, got {type(obj).__name__}")
    specs = []
    for item in items:
        if not isinstance(item, AppSpec):
            raise TypeError(f"expected AppSpec, got {type(item).__name__}")
        item.source = source
        specs.append(item)
    return specs


def discover_entry_point_apps(logger: logging.Logger, group: str = APPS_GROUP) -> List[AppSpec]:
    """Load the ``AppSpec`` objects advertised by installed packages.

    A plugin that fails to import or is malformed is logged and skipped; it can
    never stop the portal from starting.
    """
    specs: List[AppSpec] = []
    for ep in _entry_points(group):
        try:
            specs.extend(_as_specs(ep.load(), source=f"entry point {ep.name} ({ep.value})"))
            logger.info("Loaded app plugin '%s' from %s", ep.name, ep.value)
        except Exception:
            logger.exception("Skipping app plugin '%s'", ep.name)
    return specs


def _legacy_to_specs(name: str, reg: Any, source: str) -> List[AppSpec]:
    if not isinstance(reg, dict):
        reg = {
            "name": getattr(reg, "name", name),
            "apps": getattr(reg, "apps", {}),
            "description": getattr(reg, "description", ""),
        }
    description = str(reg.get("description") or "")
    routes = dict(reg.get("apps") or {})
    specs = []
    for route, factory in routes.items():
        path = normalise_path(route)
        if not path:
            continue  # the legacy host protected "/"; the portal owns it too
        title = description if description and len(routes) == 1 else path
        specs.append(
            AppSpec(title=title, description=description, path=path, factory=factory, source=source)
        )
    return specs


def discover_legacy_plugins(
    plugin_config: Optional[dict], logger: logging.Logger, group: str = LEGACY_GROUP
) -> "tuple[List[AppSpec], Dict[str, str]]":
    """Adapt ``dms_datastore_ui.server_plugins`` plugins to ``AppSpec`` s."""
    plugin_config = plugin_config if isinstance(plugin_config, dict) else {}
    specs: List[AppSpec] = []
    static_dirs: Dict[str, str] = {}
    for ep in _entry_points(group):
        try:
            reg = ep.load()(plugin_config.get(ep.name, {}))
            source = f"legacy plugin {ep.name} ({ep.value})"
            found = _legacy_to_specs(ep.name, reg, source)
            specs.extend(found)
            static = reg.get("static_dirs") if isinstance(reg, dict) else getattr(reg, "static_dirs", {})
            static_dirs.update(static or {})
            logger.info("Loaded legacy plugin '%s' (%d app(s))", ep.name, len(found))
        except Exception:
            logger.exception("Skipping legacy plugin '%s'", ep.name)
    return specs, static_dirs


def _apply_yaml_app(specs: Dict[str, AppSpec], entry: dict, logger: logging.Logger) -> None:
    """Add a YAML-defined app, or adjust an installed plugin's app with the same path."""
    unknown = set(entry) - _SPEC_FIELDS
    if unknown:
        raise ValueError(f"unknown field(s) {sorted(unknown)}")
    path = normalise_path(entry.get("path", ""))
    existing = specs.get(path) if path else None
    defines_app = "factory" in entry or "url" in entry
    if existing is not None and not defines_app:
        changes = {k: v for k, v in entry.items() if k not in ("path",)}
        if "config" in changes:  # YAML settings are merged over the plugin's defaults
            changes["config"] = {**existing.config, **(changes["config"] or {})}
        specs[path] = existing.updated(**changes)
        return
    if existing is not None:
        logger.info("YAML replaces the app at '/%s' defined by %s", path, existing.source)
    spec = AppSpec(**entry, source="yaml")
    specs[spec.path] = spec


def build_registry(config: Optional[dict] = None, logger: Optional[logging.Logger] = None) -> Registry:
    """Combine every source of apps; the YAML file wins over installed plugins."""
    logger = logger or logging.getLogger("dms_datastore_portal")
    config = config or {}
    portal_cfg = config.get("portal") or {}
    base_dir = Path(config.get("_base_dir", "."))
    settings = PortalSettings(
        **{k: v for k, v in portal_cfg.items() if k in PortalSettings.__dataclass_fields__}
    )
    if settings.logo and not Path(settings.logo).is_absolute():
        settings.logo = str((base_dir / settings.logo).resolve())

    specs: Dict[str, AppSpec] = {}

    def _add(found: Iterable[AppSpec]) -> None:
        for spec in found:
            if spec.path in specs:
                logger.warning(
                    "Duplicate app path '/%s': keeping %s, ignoring %s",
                    spec.path, specs[spec.path].source, spec.source,
                )
                continue
            specs[spec.path] = spec

    _add(discover_entry_point_apps(logger))
    legacy_specs, legacy_static = discover_legacy_plugins(config.get("plugins"), logger)
    _add(legacy_specs)

    for entry in config.get("apps") or []:
        try:
            _apply_yaml_app(specs, dict(entry), logger)
        except Exception:
            logger.exception("Skipping invalid app entry in config: %r", entry)

    static_dirs = _static_dirs(config.get("static_dirs"), base_dir, logger)
    for prefix, directory in legacy_static.items():
        static_dirs.setdefault(normalise_path(prefix), str(directory))
    return Registry(settings=settings, specs=list(specs.values()), static_dirs=static_dirs)


def _static_dirs(raw, base_dir: Path, logger: logging.Logger) -> Dict[str, str]:
    pairs = []
    if isinstance(raw, dict):
        pairs = list(raw.items())
    elif isinstance(raw, list):
        pairs = [(i.get("prefix"), i.get("path")) for i in raw if isinstance(i, dict)]
    result = {}
    for prefix, directory in pairs:
        if not prefix or not directory:
            logger.warning("Ignoring static_dirs entry with missing prefix/path: %r", (prefix, directory))
            continue
        full = Path(directory)
        full = full if full.is_absolute() else base_dir / full
        if full.is_dir():
            result[normalise_path(prefix)] = str(full)
        else:
            logger.warning("Ignoring static dir %s (not a directory)", full)
    return result
