"""The smallest possible app: a function returning a Panel object.

It is not registered by an entry point; ``examples/apps.yaml`` lists it, which
is the quickest way to add an app without packaging anything.
"""

import panel as pn


def make_app():
    return pn.pane.Markdown(
        "# Hello from a YAML-registered app\n\n"
        "This function takes no arguments and returns a Markdown pane. "
        "The portal wraps it in a page with the logo and an **All apps** link."
    )
