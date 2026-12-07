# dms_datastore_portal

A landing page and plugin host for web apps built on the DWR Delta Modeling datastore.

```
https://<host>/                 landing page: one card per app
https://<host>/datastore        an app hosted by the portal
https://<host>/tide-explorer    another one (each has an "All apps" link back to /)
```

- **Add an app** by installing a package that exposes an `AppSpec` (entry point), by listing a
  function in a YAML file, or by adding a card that links to an app hosted elsewhere.
- **Apps are Panel**, so they stay inside the portal's URL space and can link back to it.
- One Panel server, one cookie/session setup, `/health` and `/ready` routes for platform probes.

Start here: **[docs/writing-a-plugin.md](docs/writing-a-plugin.md)**.

## Try it

```bash
pip install --no-deps -e .
pip install --no-deps -e examples/portal_sample_plugin
dms-datastore-portal serve --config examples/apps.yaml --show
```

## Develop

```bash
python -m pytest tests/
```

## Layout

| Module | Role |
|---|---|
| `dms_datastore_portal/spec.py` | `AppSpec` (what a plugin writes) and `AppContext` (what a factory receives) |
| `dms_datastore_portal/registry.py` | Finds apps: entry points, legacy `server_plugins` adapter, YAML |
| `dms_datastore_portal/landing.py` | The landing page |
| `dms_datastore_portal/server.py` | Wraps factories, hooks, `/health` + `/ready`, `pn.serve` settings |
| `examples/` | Sample plugin package and sample `apps.yaml` |
| `deploy/` | Azure deployment: web app creation, upload, startup script (see [docs/deploying-to-azure.md](docs/deploying-to-azure.md)) |

Depends on [dvue](https://github.com/CADWRDeltaModeling/dvue) for the session cookie handler and
health routes.
