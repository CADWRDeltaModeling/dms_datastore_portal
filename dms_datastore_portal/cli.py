import logging
import sys

import click

from . import __version__
from .registry import build_registry, load_config

CONTEXT_SETTINGS = dict(help_option_names=["-h", "--help"])


def _logging(verbose: bool) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s %(name)s %(levelname)s %(message)s",
        stream=sys.stderr,
    )


config_option = click.option(
    "--config",
    "config_path",
    default=None,
    type=click.Path(exists=True, dir_okay=False, readable=True),
    help="YAML file with portal settings and extra apps (see docs/writing-a-plugin.md).",
)


@click.group(context_settings=CONTEXT_SETTINGS)
def main():
    """DMS Datastore Portal: a landing page for apps built on the datastore."""


@main.command(help="Print the version.")
def version():
    click.echo(__version__)


@main.command("list-apps", help="Show which apps would appear on the portal and where each came from.")
@config_option
@click.option("-v", "--verbose", is_flag=True)
def list_apps(config_path, verbose):
    _logging(verbose)
    registry = build_registry(load_config(config_path))
    if not registry.specs:
        click.echo("No apps registered.")
    for spec in sorted(registry.specs, key=lambda s: (s.order, s.title.lower())):
        kind = f"-> {spec.url}" if not spec.hosted else f"/{spec.path}"
        state = ("" if spec.enabled else "  [disabled]") + ("  [stateless]" if spec.stateless else "")
        click.echo(f"{spec.title:<32} {kind:<40} {spec.source}{state}")


@main.command(help="Serve the portal.")
@config_option
@click.option("--port", default=5006, show_default=True, help="Port to serve on.")
@click.option("--address", default="127.0.0.1", show_default=True, help="Address to bind (use 0.0.0.0 in a container).")
@click.option("--show/--no-show", default=False, help="Open a browser tab.")
@click.option("--state-dir", default=".portal_state", show_default=True, help="Per-app private state directory.")
@click.option("-v", "--verbose", is_flag=True)
def serve(config_path, port, address, show, state_dir, verbose):
    from .server import serve as serve_portal

    _logging(verbose)
    registry = build_registry(load_config(config_path))
    serve_portal(registry, port=port, address=address, show=show, state_dir=state_dir)


if __name__ == "__main__":
    sys.exit(main())
