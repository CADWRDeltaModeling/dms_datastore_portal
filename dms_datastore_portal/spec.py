"""``AppSpec`` -- the one object a plugin author writes -- and ``AppContext``."""

from __future__ import annotations

import importlib
import inspect
import logging
import re
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple, Union

import panel as pn
import panel_material_ui as pmui

# Paths the Panel/Bokeh server or the portal itself already answers on.
RESERVED_PATHS = frozenset(
    {"health", "ready", "static", "ws", "autoload.js", "metadata", "favicon.ico", "assets"}
)

HOME_CSS_CLASS = "portal-home"  # marks the link back to the landing page

_SLUG = re.compile(r"[^a-z0-9]+")

Callback = Union[Callable[..., Any], str, None]


def normalise_path(path: str) -> str:
    """``"/Gap/Explorer/"`` -> ``"Gap/Explorer"``; the root is ``""``."""
    return str(path).strip().strip("/")


def slugify(text: str) -> str:
    return _SLUG.sub("-", str(text).lower()).strip("-")


def resolve_callable(ref: Callback) -> Optional[Callable[..., Any]]:
    """Return *ref* as a callable; ``"package.module:function"`` is imported lazily."""
    if ref is None or callable(ref):
        return ref
    if not isinstance(ref, str) or ":" not in ref:
        raise ValueError(f"Expected a callable or 'package.module:function', got {ref!r}")
    module_name, _, attr = ref.partition(":")
    obj = importlib.import_module(module_name)
    for part in attr.split("."):
        obj = getattr(obj, part)
    if not callable(obj):
        raise TypeError(f"{ref!r} is not callable")
    return obj


def _wants_argument(func: Callable[..., Any]) -> bool:
    """True when *func* can/must be given a first positional argument (the context)."""
    try:
        params = inspect.signature(func).parameters.values()
    except (TypeError, ValueError):
        return False
    return any(
        p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD, p.VAR_POSITIONAL)
        for p in params
    )


def call_with_context(func: Callable[..., Any], ctx: "AppContext"):
    """Call *func* with ``ctx`` when it accepts an argument, else with none."""
    return func(ctx) if _wants_argument(func) else func()


@dataclass
class AppSpec:
    """Describes one app shown on the portal.

    Exactly one of ``factory`` and ``url`` is required:

    * ``factory`` -- hosted by the portal at ``/<path>``.  A callable, or the
      string ``"package.module:function"`` (imported only when needed).  It is
      called once per browser session, with no argument or with an
      :class:`AppContext`, and returns a Panel object or template.
    * ``url`` -- an app hosted elsewhere; the portal only shows a card linking to it.
    """

    title: str
    description: str = ""
    path: str = ""
    factory: Callback = None
    url: Optional[str] = None
    tags: List[str] = field(default_factory=list)
    icon: str = "apps"  # a Material icon name
    order: int = 100  # lower comes first on the landing page; ties sort by title
    config: Dict[str, Any] = field(default_factory=dict)
    extensions: Tuple[str, ...] = ()  # Panel extensions, loaded once at server start
    preload: Callback = None  # ``f(ctx)``: runs synchronously before the server starts
    on_startup: Callback = None  # ``f(ctx)``: once, in a background thread, at server start
    ready: Callback = None  # ``f(ctx) -> (bool, detail)``: contributes to ``/ready``
    enabled: bool = True
    # A simple dashboard that keeps nothing per visitor: everything it shows is a function of the
    # URL (and shared, cached data).  The portal serves it without the browser identity cookie,
    # so no visitor identity is minted or looked up.  Leave False for apps that remember a
    # user's session (the datastore explorer, the CDEC map).
    stateless: bool = False
    source: str = "code"  # where the spec came from; shown by ``list-apps``

    def __post_init__(self):
        if not str(self.title).strip():
            raise ValueError("AppSpec needs a title")
        if (self.factory is None) == (self.url is None):
            raise ValueError(f"AppSpec {self.title!r}: give exactly one of 'factory' or 'url'")
        self.path = normalise_path(self.path) or slugify(self.title)
        if self.factory is not None and self.path.split("/")[0] in RESERVED_PATHS:
            raise ValueError(f"AppSpec {self.title!r}: path {self.path!r} is reserved")
        self.tags = list(self.tags or [])
        self.extensions = tuple(self.extensions or ())
        self.config = dict(self.config or {})

    @property
    def hosted(self) -> bool:
        return self.factory is not None

    @property
    def href(self) -> str:
        """Where the landing page card points."""
        return self.url if self.url is not None else f"/{self.path}"

    def updated(self, **changes) -> "AppSpec":
        """Copy with *changes* applied (used when YAML overrides a plugin's spec)."""
        return replace(self, **changes)


@dataclass
class AppContext:
    """What the portal hands to an app's factory and hooks."""

    spec: AppSpec
    state_dir: Path  # private, writable directory for this app
    home_url: str = "/"
    home_label: str = "All apps"
    logo: Optional[str] = None
    cookie_name: str = "dvue_user_id"  # the portal-wide browser identity cookie (unused when stateless)
    logger: logging.Logger = field(default_factory=lambda: logging.getLogger("dms_datastore_portal"))

    @property
    def stateless(self) -> bool:
        """True for an app served without per-visitor state (see ``AppSpec.stateless``)."""
        return self.spec.stateless

    @property
    def config(self) -> Dict[str, Any]:
        """Settings for this app from the portal's YAML file."""
        return self.spec.config

    def home_button(self):
        return pmui.Button(
            label=self.home_label,
            icon="home",
            href=self.home_url,
            target="_self",
            variant="text",
            color="light",
            css_classes=[HOME_CSS_CLASS],
        )

    def page(self, title: Optional[str] = None, main=(), sidebar=(), **kwargs):
        """A ``pmui.Page`` with the portal's logo and a link back to the landing page.

        Use this for apps that are plain Panel; apps built on ``dvue.DataUI``
        already own their page and get the link added by the portal.
        """
        options = dict(kwargs)
        if self.logo:
            options.setdefault("logo", self.logo)
        header = [*options.pop("header", ()), self.home_button()]
        return pmui.Page(
            title=title or self.spec.title,
            main=list(main),
            sidebar=list(sidebar),
            header=header,
            **options,
        )

    def error_page(self, message: str):
        return self.page(
            main=[pn.pane.Alert(f"**{self.spec.title}** could not be loaded.\n\n{message}", alert_type="danger")]
        )
