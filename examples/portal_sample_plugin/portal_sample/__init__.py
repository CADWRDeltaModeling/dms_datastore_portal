"""A sample portal plugin.

Installing this package (``pip install -e examples/portal_sample_plugin``) is all
it takes for "Tide Explorer" to appear on the portal: the entry point in
``pyproject.toml`` points at ``TIDE_APP`` below.
"""

from dms_datastore_portal import AppSpec

TIDE_APP = AppSpec(
    title="Tide Explorer (sample)",
    description=(
        "A self-contained sample app: build a synthetic tide from M2 and S2 "
        "constituents and watch the spring-neap cycle emerge. Shows the "
        "`AppSpec`, the app context, and the startup/ready hooks."
    ),
    path="tide-explorer",
    tags=["sample", "plugin"],
    icon="waves",
    order=10,
    stateless=True,  # everything on the page is a function of its controls: no per-visitor state
    # Imported only when someone opens the app, not when the portal starts.
    factory="portal_sample.tide_explorer:make_app",
    on_startup="portal_sample.tide_explorer:warm_up",
    ready="portal_sample.tide_explorer:is_ready",
)
