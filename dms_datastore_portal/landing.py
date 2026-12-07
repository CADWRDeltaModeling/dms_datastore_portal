"""The landing page: one card per registered app."""

from __future__ import annotations

from typing import Optional

import panel as pn
import panel_material_ui as pmui

from .registry import Registry
from .spec import AppSpec


def _card(spec: AppSpec) -> pmui.Card:
    external = not spec.hosted
    parts = []
    if spec.description:
        parts.append(pn.pane.Markdown(spec.description, margin=(0, 10)))
    if spec.tags:
        parts.append(
            pn.Row(*[pmui.Chip(label=t, size="small", margin=(0, 4)) for t in spec.tags], margin=(0, 6))
        )
    parts.append(
        pmui.Button(
            label="Open (external site)" if external else "Open",
            icon="open_in_new" if external else "arrow_forward",
            href=spec.href,
            target="_blank" if external else "_self",
            variant="contained",
            margin=(10, 10),
        )
    )
    return pmui.Card(
        *parts,
        title=spec.title,
        collapsible=False,
        width=360,
        min_height=190,
        margin=10,
        elevation=3,
    )


def make_landing_page(registry: Registry, logo: Optional[str] = None):
    """Build the landing page for the apps currently in *registry*."""
    settings = registry.settings
    cards = [_card(spec) for spec in registry.visible()]
    if cards:
        body = pn.FlexBox(*cards, justify_content="flex-start", align_content="flex-start")
    else:
        body = pn.pane.Alert(
            "No apps are registered. Install a plugin package or pass `--config apps.yaml`; "
            "see docs/writing-a-plugin.md.",
            alert_type="info",
        )
    main = pn.Column(
        pn.pane.Markdown(f"## {settings.title}\n\n{settings.subtitle}", margin=(10, 10)),
        body,
        sizing_mode="stretch_width",
    )
    options = {"logo": logo or settings.logo} if (logo or settings.logo) else {}
    return pmui.Page(title=settings.title, main=[main], **options)
