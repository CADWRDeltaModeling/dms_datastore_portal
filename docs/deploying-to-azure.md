# Deploying the portal to Azure

The portal runs as **its own App Service**, independent of the existing apps. It reuses the production
datastore app's container image, App Service plan and Azure Files share, but has its own site, its own
directory on the share (`dms_datastore_portal/`) and its own state, so deploying or breaking it does not touch
any existing app.

| | |
|---|---|
| Web app | `deltadash` (parameter) in `dwrbdo_dash_rg` |
| Plan | the shared `ASP-dwrbdodashrg-aa71` (P3v3) |
| Image | `conda-dms_datastore_portal`: the datastore image plus the portal and its plugins, built by the deploy script (see below). `-NoImageBuild` puts the site back on `conda-dms_datastore_ui` |
| Share | `dwrbdodashstore/data`, mounted at `/home/data` (as in the other apps) |
| Code | `/home/data/dms_datastore_portal` (`run_server.sh`, `apps.yaml`, `logo.png`, `src/<package>`) |
| Probes | health check `/health`; startup probe `/ready` |

## How it works

`deploy/deploy_to_azure.ps1` stages the portal, `dvue`, `cdec_maps`, `dms_datastore_ui`, `d1641_compliance` and the
sample plugin from their **git working trees** (tracked and untracked-but-not-ignored files, so data directories and
caches never upload), adds `deploy/run_server.sh`, `deploy/apps.azure.yaml` (as `apps.yaml`) and the logo, and copies
them to the share with azcopy (configuration and the start script: changing them needs no image build).

It then builds the packages **into a container image** in the registry (`az acr build`, `deploy/Dockerfile.portal`,
derived from the datastore image, so no local Docker is needed) and points the site at the new tag. The image holds
what `run_server.sh` used to install at every start, so a start does no `pip` and needs neither PyPI nor GitHub:
`run_server.sh` sees `/opt/portal_baked` and goes straight to `dms-datastore-portal serve --config apps.yaml`. On the
plain datastore image (no marker) `run_server.sh` still installs from `./src` as before, so `-NoImageBuild` is a
working rollback. Uploading sources instead of installing from GitHub lets feature branches be tried on the portal
**before** they are merged and published; the staging step prints the branch of every repository.

Effect on a restart (measured): the app inside the container is serving about 4 s after it starts and fully warm
(D-1641 data loaded, every tab built) about 12 s after, instead of about 2 minutes of installing first. Azure's own
warm-up probe adds roughly 100 s on top that this does not change.

The team's Azure DevOps pipeline (`docker-dash` / `CADWRDeltaModeling.conda-pack-docker`) builds conda-environment
images from an `environment.yml` and is the way to own an image long term; this repo does not use it yet because it
bakes in dependencies only and needs the packages on GitHub (see *Merging later*).

The datastore plugin runs with `cache: restore` here: a fresh container restores the snapshot that the production
datastore app publishes (read-only), and never warms or publishes, so the portal cannot disturb production's cache.
CDEC reads its saved data from `/home/data/cdec-maps/cdec_db`. Both locations are set in `deploy/apps.azure.yaml`.

## Steps

```powershell
az login
./deploy/deploy_to_azure.ps1 -CreateWebApp -RestartApp -WhatIf   # prints what would happen; changes nothing
./deploy/deploy_to_azure.ps1 -CreateWebApp -RestartApp            # create, upload, restart, wait for /ready
./deploy/deploy_to_azure.ps1 -RestartApp                          # later code updates
./deploy/deploy_to_azure.ps1 -CopyFiles:$false -RestartApp        # restart only
```

`-CreateWebApp` reads the container registry login, the storage key and `CARTO_API_KEY` from Azure **at run
time** and never prints or stores them (Azure does not return the registry password from app settings, so it is read from
the registry's admin login). Re-running it on an existing site only fills in what is missing (container, mount) and
re-applies the portal's settings, so a half-finished creation can be resumed. Parameters (`-WebAppName`,
`-PlanName`, `-SourceWebApp`, `-RemoteAppDir`, ...) have the values above as defaults.

## After the first deploy

- Open `https://<WebAppName>.azurewebsites.net/`: the landing page lists the datastore, CDEC and the sample apps.
- `/ready` answers 503 with the reason (for example `datastore: restoring cache snapshot`) until every app is warm.
- The first start installs packages and restores the cache snapshot, so allow several minutes.

## Merging later

Once the portal is proven, merge the `feature/portal-hosting` (dvue), `feature/portal-plugin` (cdec_maps,
dms_datastore_ui) branches and change `run_server.sh` to install from GitHub instead of `./src`. The existing apps
pick up the merged dvue on their next restart; `dvue.hosting` does nothing unless a host configures it.
