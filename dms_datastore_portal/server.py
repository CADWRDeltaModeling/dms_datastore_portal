"""Serve the landing page and every hosted app from one Panel server."""

from __future__ import annotations

import logging
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import panel as pn
import panel_material_ui as pmui

from .landing import make_landing_page
from .registry import Registry
from .spec import HOME_CSS_CLASS, AppContext, AppSpec, call_with_context, resolve_callable

logger = logging.getLogger("dms_datastore_portal")


def _has_home_button(page) -> bool:
    return any(HOME_CSS_CLASS in (getattr(c, "css_classes", None) or []) for c in page.header)


def _decorate(result: Any, ctx: AppContext):
    """Make whatever a factory returned look like a portal page with a way home."""
    if result is None:  # the factory already called ``.servable()``
        return None
    if isinstance(result, pmui.Page):
        if not _has_home_button(result):
            result.header = [*result.header, ctx.home_button()]
        return result
    if isinstance(result, pn.template.base.BaseTemplate):
        return result  # a non-Material template: the app owns its navigation
    return ctx.page(main=[result])


def wrap_factory(spec: AppSpec, ctx: AppContext) -> Callable[[], Any]:
    """The per-session app function handed to ``pn.serve`` for *spec*.

    The plugin's factory is imported on first use, so installing many plugins
    costs nothing until a visitor opens one, and a factory that fails shows an
    error page with the link home instead of an opaque server error.
    """

    def app():
        try:
            factory = resolve_callable(spec.factory)
            return _decorate(call_with_context(factory, ctx), ctx)
        except Exception as exc:
            ctx.logger.exception("App '/%s' failed to build", spec.path)
            return ctx.error_page(f"`{type(exc).__name__}: {exc}`\n\nSee the server log for details.")

    app.__name__ = f"portal_app_{spec.path.replace('/', '_')}"
    return app


def make_contexts(
    registry: Registry, state_dir: Path, home_url: str = "/", cookie_name: str = "dvue_user_id"
) -> Dict[str, AppContext]:
    contexts = {}
    for spec in registry.visible():
        app_state = Path(state_dir) / spec.path.replace("/", "_")
        if spec.hosted:
            app_state.mkdir(parents=True, exist_ok=True)
        contexts[spec.path] = AppContext(
            spec=spec,
            state_dir=app_state,
            home_url=home_url,
            logo=registry.settings.logo,
            cookie_name=cookie_name,
            logger=logging.getLogger(f"dms_datastore_portal.app.{spec.path}"),
        )
    return contexts


def build_apps(registry: Registry, contexts: Dict[str, AppContext]) -> Dict[str, Callable[[], Any]]:
    """The ``{route: app function}`` mapping for ``pn.serve``: landing at ``/`` plus each app."""
    apps: Dict[str, Callable[[], Any]] = {
        "": lambda: make_landing_page(registry, logo=registry.settings.logo)
    }
    for spec in registry.hosted():
        apps[spec.path] = wrap_factory(spec, contexts[spec.path])
    return apps


def make_ready_check(
    registry: Registry, contexts: Dict[str, AppContext]
) -> Callable[[], Tuple[bool, str]]:
    """``/ready`` is 200 only when every app that declared a ``ready`` hook says so."""
    checks = [(s, contexts[s.path]) for s in registry.hosted() if s.ready is not None]

    def is_ready() -> Tuple[bool, str]:
        waiting: List[str] = []
        for spec, ctx in checks:
            try:
                ok, detail = call_with_context(resolve_callable(spec.ready), ctx)
            except Exception as exc:
                ok, detail = False, f"check failed: {exc}"
            if not ok:
                waiting.append(f"{spec.path}: {detail}")
        return (not waiting), ("ready" if not waiting else "; ".join(waiting))

    return is_ready


def run_preload_hooks(registry: Registry, contexts: Dict[str, AppContext]) -> None:
    """Run each app's ``preload(ctx)`` synchronously, before the server starts.

    For heavy imports whose module-level ``pn.extension``/``hv.extension`` calls
    must not happen inside a live session.  A failing preload is logged and the
    app is left to fail (with an error page) when opened; it never stops the portal.
    """
    for spec in registry.hosted():
        if spec.preload is None:
            continue
        started = time.perf_counter()
        try:
            call_with_context(resolve_callable(spec.preload), contexts[spec.path])
            logger.info("preload for '/%s' took %.1fs", spec.path, time.perf_counter() - started)
        except Exception:
            logger.exception("preload failed for '/%s'", spec.path)


def run_startup_hooks(registry: Registry, contexts: Dict[str, AppContext]) -> List[threading.Thread]:
    """Run each app's ``on_startup(ctx)`` in a background thread, so slow warm-ups never delay serving."""
    threads = []
    for spec in registry.hosted():
        if spec.on_startup is None:
            continue

        def _run(spec=spec, ctx=contexts[spec.path]):
            started = time.perf_counter()
            try:
                call_with_context(resolve_callable(spec.on_startup), ctx)
                ctx.logger.info("on_startup finished in %.1fs", time.perf_counter() - started)
            except Exception:
                ctx.logger.exception("on_startup failed for '/%s'", spec.path)

        thread = threading.Thread(target=_run, name=f"startup-{spec.path}", daemon=True)
        thread.start()
        threads.append(thread)
    return threads


def _configure_home_link() -> None:
    """Make dvue-based pages carry the link back to the landing page."""
    from dvue import hosting

    hosting.configure_home("/", "All apps")


def serve(
    registry: Registry,
    *,
    port: int = 5006,
    address: str = "127.0.0.1",
    show: bool = False,
    state_dir: str = ".portal_state",
    cookie_name: str = "dvue_user_id",
    threaded: bool = False,
    **serve_kwargs,
):
    """Start the portal.  With ``threaded=True`` returns the running server (used by tests)."""
    from dvue.session_persistence import health_patterns, install_session_handler

    # Must run before the Bokeh server is created.  It also makes Azure's own
    # pings (Always On, health check) cost nothing instead of building a session.
    # Stateless apps, and the landing page (which keeps nothing), are served without the identity cookie.
    install_session_handler(
        cookie_name=cookie_name, stateless_paths=["", *(s.path for s in registry.hosted() if s.stateless)]
    )

    extensions = sorted({e for s in registry.hosted() for e in s.extensions})
    pn.extension(
        *extensions,
        notifications=True,
        reconnect=True,
        design="material",
        disconnect_notification="Connection lost, try reloading the page!",
    )

    contexts = make_contexts(registry, Path(state_dir), cookie_name=cookie_name)
    run_preload_hooks(registry, contexts)
    # Preloaded modules may switch Panel's design (e.g. to "native"); every page is Material.
    pn.extension(design="material")
    _configure_home_link()
    apps = build_apps(registry, contexts)
    run_startup_hooks(registry, contexts)

    options = dict(
        port=port,
        address=address,
        show=show,
        threaded=threaded,
        static_dirs=registry.static_dirs,
        # The browser tab title of each route (otherwise Panel says "Panel Application" everywhere).
        title={"": registry.settings.title, **{spec.path: spec.title for spec in registry.hosted()}},
        # /health: liveness, always 200.  /ready: 200 once every app's ready hook agrees.
        extra_patterns=health_patterns("/health", "/ready", make_ready_check(registry, contexts)),
        allow_websocket_origin=["*"],
        keep_alive=30000,
        # Bounded: orphaned sessions from cookie-less pings must not accumulate forever.
        unused_session_lifetime_milliseconds=1_800_000,
        # Bokeh's 5 minute default makes idle tabs unable to reconnect.
        session_token_expiration=2_592_000,
    )
    options.update(serve_kwargs)
    logger.info("Serving %s on http://%s:%s/", ", ".join("/" + r for r in apps), address, port)
    return pn.serve(apps, **options)
