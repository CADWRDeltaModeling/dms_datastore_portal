import panel as pn
import pytest

from dms_datastore_portal.spec import AppContext, AppSpec, call_with_context, resolve_callable


def test_requires_exactly_one_of_factory_or_url():
    with pytest.raises(ValueError):
        AppSpec(title="x")
    with pytest.raises(ValueError):
        AppSpec(title="x", factory=lambda: None, url="http://example.org")


def test_path_is_normalised_or_derived_from_title():
    assert AppSpec(title="x", path="/Gap/Explorer/", factory=lambda: None).path == "Gap/Explorer"
    assert AppSpec(title="Gap Explorer!", factory=lambda: None).path == "gap-explorer"


def test_reserved_paths_are_rejected_for_hosted_apps_only():
    with pytest.raises(ValueError):
        AppSpec(title="x", path="health", factory=lambda: None)
    assert AppSpec(title="x", path="health", url="http://example.org").href == "http://example.org"


def test_href_for_hosted_app():
    assert AppSpec(title="x", path="a/b", factory=lambda: None).href == "/a/b"


def test_resolve_callable_imports_lazily_by_name():
    assert resolve_callable("os.path:join") is __import__("os").path.join
    with pytest.raises(ValueError):
        resolve_callable("not-a-reference")


def test_factory_receives_context_only_when_it_accepts_an_argument(tmp_path):
    ctx = AppContext(spec=AppSpec(title="x", factory=lambda: None), state_dir=tmp_path)
    assert call_with_context(lambda: "no-arg", ctx) == "no-arg"
    assert call_with_context(lambda c: c, ctx) is ctx


def test_context_page_has_home_link(tmp_path):
    ctx = AppContext(spec=AppSpec(title="My App", factory=lambda: None), state_dir=tmp_path, home_url="/portal/")
    page = ctx.page(main=[pn.pane.Markdown("hi")])
    assert page.title == "My App"
    home = page.header[-1]
    assert home.href == "/portal/"
