import socket
import time
import urllib.error
import urllib.request

import panel as pn
import panel_material_ui as pmui
import pytest

from dms_datastore_portal import server
from dms_datastore_portal.registry import PortalSettings, Registry
from dms_datastore_portal.spec import AppContext, AppSpec


def ctx_for(spec, tmp_path):
    return AppContext(spec=spec, state_dir=tmp_path)


def make_registry(*specs):
    return Registry(settings=PortalSettings(title="Test Portal"), specs=list(specs))


# ---- wrap_factory --------------------------------------------------------------


def test_plain_viewable_is_wrapped_in_a_page_with_home_link(tmp_path):
    spec = AppSpec(title="Plain", path="plain", factory=lambda: pn.pane.Markdown("hi"))
    page = server.wrap_factory(spec, ctx_for(spec, tmp_path))()
    assert isinstance(page, pmui.Page) and page.title == "Plain"
    assert server._has_home_button(page)


def test_returned_page_gets_home_link_once(tmp_path):
    spec = AppSpec(title="P", path="p", factory=lambda: pmui.Page(title="Mine", main=["x"]))
    ctx = ctx_for(spec, tmp_path)
    app = server.wrap_factory(spec, ctx)
    page = app()
    assert sum(server.HOME_CSS_CLASS in (c.css_classes or []) for c in page.header) == 1
    assert server._decorate(page, ctx) is page and len(page.header) == 1


def test_factory_returning_none_is_left_alone(tmp_path):
    spec = AppSpec(title="Servable", path="s", factory=lambda: None)
    assert server.wrap_factory(spec, ctx_for(spec, tmp_path))() is None


def test_factory_may_take_the_context(tmp_path):
    spec = AppSpec(title="Ctx", path="c", factory=lambda ctx: ctx.page(main=[ctx.spec.path]))
    assert server.wrap_factory(spec, ctx_for(spec, tmp_path))().title == "Ctx"


def test_failing_factory_shows_error_page_instead_of_raising(tmp_path):
    def boom():
        raise RuntimeError("kaput")

    spec = AppSpec(title="Boom", path="boom", factory=boom)
    page = server.wrap_factory(spec, ctx_for(spec, tmp_path))()
    assert isinstance(page, pmui.Page) and server._has_home_button(page)
    assert "kaput" in str(page.main[0].object)


def test_unimportable_lazy_factory_is_reported_the_same_way(tmp_path):
    spec = AppSpec(title="Missing", path="missing", factory="no_such_module_xyz:make")
    assert server._has_home_button(server.wrap_factory(spec, ctx_for(spec, tmp_path))())


# ---- hooks ---------------------------------------------------------------------


def test_ready_check_waits_for_every_hook(tmp_path):
    flags = {"a": True, "b": False}
    specs = [
        AppSpec(title="A", path="a", factory=lambda: None, ready=lambda: (flags["a"], "a warming")),
        AppSpec(title="B", path="b", factory=lambda ctx: None, ready=lambda ctx: (flags["b"], "b warming")),
        AppSpec(title="NoHook", path="n", factory=lambda: None),
    ]
    registry = make_registry(*specs)
    check = server.make_ready_check(registry, server.make_contexts(registry, tmp_path))
    assert check() == (False, "b: b warming")
    flags["b"] = True
    assert check() == (True, "ready")


def test_ready_check_treats_a_crashing_hook_as_not_ready(tmp_path):
    def bad():
        raise RuntimeError("nope")

    registry = make_registry(AppSpec(title="A", path="a", factory=lambda: None, ready=bad))
    ok, detail = server.make_ready_check(registry, server.make_contexts(registry, tmp_path))()
    assert not ok and "nope" in detail


def test_startup_hooks_run_in_background_and_failures_are_contained(tmp_path):
    seen = []

    def bad(ctx):
        raise RuntimeError("startup failed")

    registry = make_registry(
        AppSpec(title="A", path="a", factory=lambda: None, on_startup=lambda ctx: seen.append(ctx.spec.path)),
        AppSpec(title="B", path="b", factory=lambda: None, on_startup=bad),
    )
    for thread in server.run_startup_hooks(registry, server.make_contexts(registry, tmp_path)):
        thread.join(5)
    assert seen == ["a"]


def test_preload_runs_synchronously_and_a_failure_is_contained(tmp_path):
    seen = []

    def bad(ctx):
        raise RuntimeError("import failed")

    registry = make_registry(
        AppSpec(title="Bad", path="bad", factory=lambda: None, preload=bad),
        AppSpec(title="Good", path="good", factory=lambda: None, preload=lambda ctx: seen.append(ctx.cookie_name)),
    )
    server.run_preload_hooks(registry, server.make_contexts(registry, tmp_path, cookie_name="my_cookie"))
    assert seen == ["my_cookie"]  # ran before returning, and the earlier failure did not stop it


def test_each_app_gets_its_own_state_dir(tmp_path):
    registry = make_registry(
        AppSpec(title="A", path="x/a", factory=lambda: None), AppSpec(title="B", path="b", factory=lambda: None)
    )
    contexts = server.make_contexts(registry, tmp_path)
    assert contexts["x/a"].state_dir != contexts["b"].state_dir
    assert contexts["x/a"].state_dir.is_dir() and contexts["b"].state_dir.is_dir()


def test_build_apps_has_landing_at_root_and_only_hosted_apps(tmp_path):
    registry = make_registry(
        AppSpec(title="Hosted", path="hosted", factory=lambda: None),
        AppSpec(title="External", url="https://example.org"),
        AppSpec(title="Off", path="off", factory=lambda: None, enabled=False),
    )
    apps = server.build_apps(registry, server.make_contexts(registry, tmp_path))
    assert sorted(apps) == ["", "hosted"]


# ---- the real server -----------------------------------------------------------


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _get(url, retries=20):
    for _ in range(retries):
        try:
            with urllib.request.urlopen(url, timeout=15) as r:
                return r.status, r.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode("utf-8", "replace")
        except OSError:
            time.sleep(0.25)
    raise AssertionError(f"{url} never answered")


@pytest.fixture
def live_portal(tmp_path):
    flag = {"ready": False}
    registry = make_registry(
        AppSpec(title="Alpha App", description="first", path="alpha", factory=lambda: pn.pane.Markdown("ALPHA-BODY"),
                tags=["demo"], ready=lambda: (flag["ready"], "alpha warming")),
        AppSpec(title="Beta Nested", path="group/beta", factory=lambda ctx: ctx.page(main=["BETA-BODY"])),
        AppSpec(title="Dash", path="dash", factory=lambda: pn.pane.Markdown("DASH-BODY"), stateless=True),
        AppSpec(title="Broken App", path="broken", factory=lambda: 1 / 0),
        AppSpec(title="Away", description="elsewhere", url="https://example.org/away"),
    )
    port = _free_port()
    srv = server.serve(registry, port=port, state_dir=str(tmp_path), threaded=True)
    try:
        yield f"http://127.0.0.1:{port}", flag
    finally:
        srv.stop()


def test_live_server_routes(live_portal):
    base, flag = live_portal

    status, body = _get(base + "/health")
    assert status == 200 and body.startswith("ok")

    status, body = _get(base + "/ready")  # the alpha app is still "warming"
    assert status == 503 and "alpha: alpha warming" in body
    flag["ready"] = True
    assert _get(base + "/ready")[0] == 200

    status, body = _get(base + "/")
    assert status == 200 and "Test Portal" in body

    for path in ("/alpha", "/group/beta", "/broken"):  # nested route and a failing app still answer
        assert _get(base + path)[0] == 200, path
    assert _get(base + "/away")[0] == 404  # external apps are links only, never routes


def _set_cookies(url):
    with urllib.request.urlopen(url, timeout=30) as r:
        return r.status, r.headers.get_all("Set-Cookie") or []


def test_each_route_has_its_own_browser_tab_title(live_portal):
    import re

    base, _ = live_portal
    _get(base + "/health")
    titles = {}
    for path in ("/", "/alpha", "/group/beta", "/dash"):
        status, body = _get(base + path)
        assert status == 200, path
        titles[path] = re.search(r"<title>(.*?)</title>", body, re.S).group(1).strip()
    assert titles == {"/": "Test Portal", "/alpha": "Alpha App", "/group/beta": "Beta Nested", "/dash": "Dash"}


def test_stateless_apps_get_no_identity_cookie_and_stateful_ones_still_do(live_portal):
    base, _ = live_portal
    _get(base + "/health")  # wait until the server answers

    status, cookies = _set_cookies(base + "/dash")
    assert status == 200 and cookies == []  # nothing about the visitor is minted

    status, cookies = _set_cookies(base + "/alpha")
    assert status == 200 and any(c.startswith("dvue_user_id=") for c in cookies)
