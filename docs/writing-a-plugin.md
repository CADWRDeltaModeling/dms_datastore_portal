# Writing an app for the DMS Datastore Portal

The portal is a landing page plus a host. Each app on it is described by a few
fields: a **title**, a **description**, and either a **function that builds the
app** (the portal serves it at `/<path>`) or a **URL** (the portal only links to
it). Apps are written in [Panel](https://panel.holoviz.org); every hosted app has an
**All apps** link in its header, so users can always get back to the landing page.

There are three ways to add an app. Pick the lightest one that fits.

| You have... | Use | Needs packaging? |
|---|---|---|
| a function that returns a Panel object | **YAML entry** (`factory:`) | no |
| a real app you want to ship and version | **Plugin package** (entry point) | yes |
| an app already hosted somewhere else | **YAML entry** (`url:`) | no |

## 1. Quick start: see the portal

```bash
conda activate dsm2ui            # or any env with panel, panel-material-ui and dvue
pip install --no-deps -e .       # the portal, from the repo root
pip install --no-deps -e examples/portal_sample_plugin   # the sample plugin
dms-datastore-portal list-apps --config examples/apps.yaml
dms-datastore-portal serve --config examples/apps.yaml --show
```

Open <http://127.0.0.1:5006/>. You should see a card for the sample **Tide Explorer**
(from the plugin package), **Hello** (from YAML), and two external cards.
`list-apps` tells you where each app came from, which is the first thing to run when an
app does not show up.

## 2. Add an app from YAML (no packaging)

Write a function that returns anything Panel can display:

```python
# my_tools.py   (must be importable: installed, or on PYTHONPATH)
import panel as pn

def make_app():
    return pn.pane.Markdown("# Hello")
```

and list it in the portal's YAML file:

```yaml
apps:
  - title: Hello
    description: One line that explains what the app is for.
    path: hello                 # served at /hello
    factory: my_tools:make_app  # "module:function", imported when first opened
    tags: [demo]
```

The portal wraps what you return in a page with the DWR logo and the **All apps**
link. If your function returns a `pmui.Page` (or a Panel template), the portal adds
the link to the Material page's header and leaves everything else alone.

## 3. Ship an app as a plugin package

A plugin is an ordinary Python package that exposes an `AppSpec` through an entry point.
Installing it is the whole deployment: no change to the portal is needed.

```python
# my_pkg/__init__.py
from dms_datastore_portal import AppSpec

GAPS = AppSpec(
    title="Gap Explorer",
    description="Where is data missing, by station and year?",
    path="gap-explorer",
    factory="my_pkg.gaps:make_app",   # or pass the function itself
    tags=["quality"],
)
```

```toml
# pyproject.toml
[project.entry-points."dms_datastore_portal.apps"]
gap_explorer = "my_pkg:GAPS"
```

The value can be one `AppSpec`, a list of them, or a function returning either, so one package
may offer several apps. The complete working example is
[`examples/portal_sample_plugin`](../examples/portal_sample_plugin).

### The factory

`factory` is called **once per browser session**. It takes no argument, or one argument:
the **app context**.

```python
def make_app(ctx):
    # ctx.config     -> this app's settings from the YAML file ({} if none)
    # ctx.state_dir  -> a private writable directory for this app
    # ctx.logger     -> logger named after the app
    # ctx.page(...)  -> a pmui.Page with the logo and the All apps link
    return ctx.page(
        title="Gap Explorer",
        main=[...],
        sidebar=[...],
    )
```

Return value:

| Returns | The portal does |
|---|---|
| a Panel object (pane, layout, widget) | wraps it with `ctx.page(main=[obj])` |
| a `pmui.Page` | adds the **All apps** link to its header |
| `None` after calling `.servable()` yourself | leaves it alone |
| raises an exception | shows an error page with the link home and logs the traceback |

A broken app never takes the portal or other apps down.

### Settings from the portal config

An app should not hard-code environment details such as where the repository lives. Read
them from `ctx.config`, and let the deployer set them in YAML:

```yaml
apps:
  - path: gap-explorer          # same path as the plugin: this adjusts it, it does not add one
    config:
      repo_dir: /home/data/continuous
```

### Startup and readiness hooks (optional)

For apps with something slow to prepare, such as an inventory or a cache:

```python
AppSpec(
    ...,
    preload="my_pkg.gaps:preload",
    on_startup="my_pkg.gaps:warm_up",
    ready="my_pkg.gaps:is_ready",
)

def preload(ctx):          # runs synchronously, once, BEFORE the server starts
    import my_pkg.heavy    # e.g. modules that call hv.extension() / pn.extension() at import

def warm_up(ctx):          # runs once, in a background thread, when the server starts
    ...

def is_ready(ctx):         # polled by the portal's /ready route
    return (done, "warming inventory")   # (bool, text shown while not ready)
```

- **`preload`** is for imports that configure Panel or HoloViews at import time. Doing that inside a
  live browser session orphans models, so the portal does it before serving. A failing preload is logged
  and only that app is affected.
- **`on_startup`** never delays the server. Make it fill a process-wide cache that the factory then reuses,
  and guard that cache with a lock: a visitor can arrive while the warm-up is still running.
- **`ready`**: `/health` is always `200` once the server is up (point a platform's health check at it).
  `/ready` is `503` until **every** app's `ready` hook returns `True`, which is what a deploy script
  should wait for. Return `True` even when a warm-up *failed* (with a message): a failing app must not hold
  `/ready` at 503 forever and cause a restart loop.

### Remembering a visitor's state

The portal sets one browser-identity cookie for all apps (`ctx.cookie_name`). Apps that persist UI state
should key it on that cookie and store it under their own `ctx.state_dir`, so apps never see each other's data:

```python
session = SessionManager(cookie_name=ctx.cookie_name, cache_dir=ctx.state_dir / "session", persist=True)
```

### Stateless dashboards

A simple dashboard that remembers nothing about a visitor should say so:

```python
AppSpec(..., stateless=True)          # or, in YAML:  {path: my-dash, stateless: true}
```

A stateless app is served **without the identity cookie**, so no visitor identity is created or looked
up (`ctx.stateless` is `True`). Keep it that way by making the page a pure function of its URL and of
shared data:

* Put every control in the URL with `pn.state.location.sync(widget, {"value": "name"})`. A link then
  reproduces the view, a reload loses nothing, and a browser reconnecting to a restarted or relocated
  container gets the same view back (the new server session is rebuilt from the URL).
* Cache shared data (not per-visitor data), under `ctx.state_dir`; that directory belongs to the app,
  not to a visitor.
* Do the slow, per-process work once, in `on_startup`, not on the first visitor's request.

Leave `stateless` off (the default) for apps that restore a user's session, such as the datastore explorer
and the CDEC map. The landing page is always served without the cookie.

### Apps built on `dvue.DataUI`

Nothing to do: the portal tells dvue where the landing page is, so every `DataUI` page (and its loading
shell) gets the **All apps** link in its header, next to the *About*/*Disclaimer* buttons. This needs a
dvue that includes `dvue.hosting`.

### Panel extensions

Panel extensions must be loaded before the server starts, not inside a session. List what
the app needs, and the portal loads them once at startup:

```python
AppSpec(..., extensions=("tabulator", "gridstack"))
```

## 4. Link to an app hosted elsewhere

```yaml
apps:
  - title: CDEC Map Explorer
    description: Browse CDEC stations on a map.
    url: https://cdecmap.azurewebsites.net/cdec-map-explorer
```

External cards open in a new tab and take no route on the portal.

## Reference

### `AppSpec` fields

| Field | Default | Meaning |
|---|---|---|
| `title` | required | Card title and page title |
| `description` | `""` | Markdown shown on the card |
| `path` | slug of the title | Served at `/<path>` (nested paths such as `a/b` work) |
| `factory` | | Function or `"module:function"`; makes the app hosted |
| `url` | | External address; makes the app a link-only card |
| `tags` | `[]` | Chips on the card |
| `order` | `100` | Lower comes first; ties sort by title |
| `config` | `{}` | Defaults for `ctx.config` (YAML is merged over them) |
| `extensions` | `()` | Panel extensions to load at startup |
| `preload`, `on_startup`, `ready` | | Hooks described above |
| `enabled` | `True` | `False` hides the app |
| `stateless` | `False` | `True` serves the app without the identity cookie (see *Stateless dashboards*) |

Give **exactly one** of `factory` and `url`. The paths `health`, `ready`, `static`, `ws`,
`autoload.js`, `metadata`, `favicon.ico` and `assets` are reserved.

### The YAML file (`--config`)

```yaml
portal:                      # all optional
  title: DMS Datastore Apps
  subtitle: ...
  logo: path/to/logo.png     # relative to this file

apps:                        # same fields as AppSpec
  - {title: ..., path: ..., factory: "module:function"}
  - {title: ..., url: "https://..."}
  - {path: some-plugin-app, title: New title, order: 5, enabled: false, config: {key: value}}

static_dirs:                 # optional: serve files at /<prefix>/...
  - {prefix: reports, path: /data/reports}

plugins:                     # settings for legacy plugins (see below)
  dsm2ui: {qual_h5: /data/qual.h5}
```

**Precedence.** Installed plugins load first, then YAML. A YAML entry with the same `path`
and **no** `factory`/`url` adjusts the installed app (its `config` is merged); one **with**
`factory`/`url` replaces it. If two plugins claim the same path, the first (by entry-point
name) wins and the second is logged as a duplicate.

### Legacy plugins

Plugins written for the old `repoui` host (entry-point group
`dms_datastore_ui.server_plugins`, `register(config) -> {"apps": {route: factory}}`) keep
working: each route becomes a card, and its settings come from `plugins.<name>` in YAML.

### CLI

```
dms-datastore-portal serve [--config FILE] [--port 5006] [--address 127.0.0.1] [--show] [--state-dir DIR]
dms-datastore-portal list-apps [--config FILE]
```

Use `--address 0.0.0.0` in a container.

## Troubleshooting

| Symptom | Check |
|---|---|
| App missing from the landing page | `list-apps -v`: the plugin may have failed to import, or a duplicate path was ignored |
| Card shows but app shows "could not be loaded" | The error page and the server log show the traceback |
| `reserved` / `exactly one of` error in the log | The `AppSpec` is invalid; fix the field named in the message |
| `/ready` stays 503 | The detail text names the app whose `ready` hook has not returned `True` |
| Extension errors in the browser console | Add the extension to `AppSpec.extensions` rather than calling `pn.extension` inside the factory |

## Migrating an existing standalone app

A worked example is [cdec_maps](https://github.com/dwr-psandhu/cdec_maps) (`cdec_maps/app.py`,
`cdec_maps/portal.py`). The checklist:

1. **Put the app factory in the package**, not in a top-level launcher script, so the portal can import
   it. Keep the old launcher as a thin wrapper around it: the standalone deployment keeps working.
2. **Accept `ctx=None`** in the factory. Take the cookie and state directory from `ctx` when hosted; the
   launcher passes its own when standalone.
3. **Move import-time Panel/HoloViews setup into `preload`**, and the one-off cache build into `on_startup`
   with a `ready` hook (and a lock around the build).
4. **Replace paths relative to the working directory** with configuration (`ctx.config`, or an environment
   variable the config sets). The portal is started from a different directory than the app's repository.
5. **Register** the `AppSpec` under `[project.entry-points."dms_datastore_portal.apps"]`. Import the portal only in
   that one module (`portal.py`), so the app does not depend on the portal.
6. **Remove any YAML card** for the app's old URL: a YAML entry with the same path replaces the plugin.

## Known limitations

- After a server restart, an open stateless page reconnects and rebuilds its view from the URL, but the
  browser's address bar stops following later control changes until the page is reloaded.
- Apps in one portal share one Python environment and one worker process. An app with conflicting
  dependencies or a large memory footprint should stay a separate deployment with a `url:` card.
