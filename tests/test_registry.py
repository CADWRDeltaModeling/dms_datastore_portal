import logging
from pathlib import Path

import pytest
from dms_datastore_portal import registry as reg
from dms_datastore_portal.spec import AppContext, AppSpec

LOG = logging.getLogger("test")


class FakeEntryPoint:
    def __init__(self, name, obj, value="fake:obj"):
        self.name, self.value, self._obj = name, value, obj

    def load(self):
        if isinstance(self._obj, Exception):
            raise self._obj
        return self._obj


@pytest.fixture
def entry_points(monkeypatch):
    """Install fake entry points: ``entry_points({group: [FakeEntryPoint, ...]})``."""

    def install(groups):
        monkeypatch.setattr(reg, "_entry_points", lambda group: groups.get(group, []))

    install({})
    return install


def spec(title, path=None, **kw):
    return AppSpec(title=title, path=path or "", factory=kw.pop("factory", lambda: None), **kw)


def test_discovers_specs_lists_and_factories_of_specs(entry_points):
    entry_points(
        {
            reg.APPS_GROUP: [
                FakeEntryPoint("one", spec("One")),
                FakeEntryPoint("many", [spec("Two"), spec("Three")]),
                FakeEntryPoint("callable", lambda: spec("Four")),
            ]
        }
    )
    registry = reg.build_registry({}, LOG)
    assert {s.title for s in registry.specs} == {"One", "Two", "Three", "Four"}
    assert all(s.source.startswith("entry point") for s in registry.specs)


def test_broken_plugin_is_skipped_not_fatal(entry_points):
    entry_points(
        {
            reg.APPS_GROUP: [
                FakeEntryPoint("broken", ImportError("missing dependency")),
                FakeEntryPoint("wrongtype", "not a spec"),
                FakeEntryPoint("good", spec("Good")),
            ]
        }
    )
    assert [s.title for s in reg.build_registry({}, LOG).specs] == ["Good"]


def test_duplicate_paths_keep_the_first_and_warn(entry_points, caplog):
    entry_points({reg.APPS_GROUP: [FakeEntryPoint("a", spec("A", "same")), FakeEntryPoint("b", spec("B", "same"))]})
    with caplog.at_level(logging.WARNING, logger="test"):
        registry = reg.build_registry({}, LOG)
    assert [s.title for s in registry.specs] == ["A"]
    assert "Duplicate app path" in caplog.text


def test_yaml_adds_hosted_and_external_apps(entry_points):
    config = {
        "apps": [
            {"title": "Hello", "path": "hello", "factory": "os.path:join", "tags": ["x"]},
            {"title": "Elsewhere", "url": "https://example.org/app"},
        ]
    }
    specs = {s.title: s for s in reg.build_registry(config, LOG).specs}
    assert specs["Hello"].hosted and specs["Hello"].source == "yaml"
    assert not specs["Elsewhere"].hosted and specs["Elsewhere"].href == "https://example.org/app"


def test_yaml_entry_without_factory_adjusts_installed_app(entry_points):
    entry_points({reg.APPS_GROUP: [FakeEntryPoint("a", spec("A", "a", config={"keep": 1, "x": 1}))]})
    config = {"apps": [{"path": "a", "title": "Renamed", "config": {"x": 2}, "enabled": False}]}
    registry = reg.build_registry(config, LOG)
    (only,) = registry.specs
    assert only.title == "Renamed" and only.config == {"keep": 1, "x": 2}
    assert registry.visible() == [] and registry.hosted() == []  # disabled apps are hidden


def test_stateless_is_off_by_default_and_yaml_can_change_it(entry_points):
    entry_points({reg.APPS_GROUP: [FakeEntryPoint("a", spec("A", "a")), FakeEntryPoint("b", spec("B", "b", stateless=True))]})
    plain = reg.build_registry({}, LOG)
    assert {s.path: s.stateless for s in plain.specs} == {"a": False, "b": True}
    config = {"apps": [{"path": "a", "stateless": True}, {"path": "b", "stateless": False}]}
    tuned = reg.build_registry(config, LOG)
    assert {s.path: s.stateless for s in tuned.specs} == {"a": True, "b": False}
    assert AppContext(spec=tuned.specs[0], state_dir=Path(".")).stateless is True


def test_yaml_entry_with_factory_replaces_installed_app(entry_points):
    entry_points({reg.APPS_GROUP: [FakeEntryPoint("a", spec("Plugin A", "a"))]})
    registry = reg.build_registry({"apps": [{"title": "Mine", "path": "a", "factory": "os.path:join"}]}, LOG)
    assert [s.title for s in registry.specs] == ["Mine"]


def test_invalid_yaml_entry_is_skipped(entry_points):
    config = {"apps": [{"title": "Bad", "factory": "os.path:join", "nonsense": 1}, {"title": "Ok", "url": "http://x"}]}
    assert [s.title for s in reg.build_registry(config, LOG).specs] == ["Ok"]


def test_visible_order_is_order_then_title(entry_points):
    config = {
        "apps": [
            {"title": "b", "url": "http://b", "order": 5},
            {"title": "a", "url": "http://a", "order": 5},
            {"title": "z", "url": "http://z", "order": 1},
        ]
    }
    assert [s.title for s in reg.build_registry(config, LOG).visible()] == ["z", "a", "b"]


def test_legacy_server_plugin_is_adapted(entry_points):
    # Shaped like dsm2ui.server_plugin.register: config in, {"apps": {route: factory}} out.
    seen = {}

    def register(config):
        seen.update(config)
        return {"name": "dsm2ui", "description": "DSM2 QUAL animation", "apps": {"animate/qual": lambda: None}}

    entry_points({reg.LEGACY_GROUP: [FakeEntryPoint("dsm2ui", register)]})
    registry = reg.build_registry({"plugins": {"dsm2ui": {"qual_h5": "x.h5"}}}, LOG)
    assert seen == {"qual_h5": "x.h5"}
    (legacy,) = registry.specs
    assert (legacy.path, legacy.title, legacy.description) == ("animate/qual", "DSM2 QUAL animation", "DSM2 QUAL animation")
    assert legacy.source.startswith("legacy plugin dsm2ui")


def test_legacy_plugin_with_no_routes_adds_nothing(entry_points):
    entry_points({reg.LEGACY_GROUP: [FakeEntryPoint("dsm2ui", lambda cfg: {"name": "dsm2ui", "apps": {}})]})
    assert reg.build_registry({}, LOG).specs == []


def test_load_config_and_relative_logo(tmp_path):
    logo = tmp_path / "logo.png"
    logo.write_bytes(b"x")
    cfg_file = tmp_path / "apps.yaml"
    cfg_file.write_text("portal:\n  title: T\n  logo: logo.png\nstatic_dirs:\n  - {prefix: files, path: .}\n")
    registry = reg.build_registry(reg.load_config(str(cfg_file)), LOG)
    assert registry.settings.title == "T"
    assert registry.settings.logo == str(logo.resolve())
    assert registry.static_dirs == {"files": str(tmp_path.resolve())}


def test_load_config_without_file_is_empty():
    assert reg.load_config(None) == {}
