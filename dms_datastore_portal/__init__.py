"""DMS Datastore Portal: a landing page and host for apps built on the datastore."""

__version__ = "0.1.0"

from .spec import AppContext, AppSpec  # noqa: E402

__all__ = ["AppSpec", "AppContext", "__version__"]
