#!/bin/sh
# Startup script for the DMS Datastore Portal web app.
#
# The App Service container mounts the Azure Files share at /home/data and runs this
# script from <share>/dms_datastore_portal (startup command "-d /home/data/dms_datastore_portal").
# deploy_to_azure.ps1 uploads the sources it installs below to ./src, so a feature
# branch can be tried on the portal before it is merged and published.
set -eu

here="$(cd "$(dirname "$0")" && pwd)"
cd "$here"

# deploy_to_azure.ps1 normally builds the packages into the container image (deploy/Dockerfile.portal)
# and leaves /opt/portal_baked in it, so a start-up does no installing at all.  Without that marker
# (the plain datastore image) everything is installed here from ./src and PyPI/GitHub, as before:
# slower (minutes) and dependent on both being reachable, but it works with any image.
if [ -f /opt/portal_baked ]; then
  echo "portal packages are baked into the image (build $(cat /opt/portal_baked)); not installing"
else
python -m pip install --upgrade "panel>=1.11.1" "panel-material-ui>=0.17.0"
# Dependencies of the cdec-maps app that a datastore-only environment may lack (no-ops when present).
python -m pip install --upgrade pyarrow dask aiohttp decorator lxml html5lib spatialpandas
# Same libraries the production datastore server keeps current; --no-deps preserves the
# container's scientific Python environment.
python -m pip install --upgrade --no-deps git+https://github.com/CADWRDeltaModeling/vtools3.git#egg=vtools
python -m pip install --upgrade --no-deps git+https://github.com/CADWRDeltaModeling/dms_datastore.git#egg=dms_datastore

# Sources uploaded by deploy_to_azure.ps1 (no .git there, hence the pretend version).
export SETUPTOOLS_SCM_PRETEND_VERSION=0.0.0
for pkg in dvue cdec_maps dms_datastore_ui d1641_compliance dms_datastore_portal portal_sample_plugin; do
  if [ -d "src/$pkg" ]; then
    python -m pip install --no-deps --force-reinstall "src/$pkg"
  fi
done

# Fail at startup, not at the first visitor, when something did not install.
python -c "
from importlib import metadata as m
apps = sorted(e.name for e in m.entry_points(group='dms_datastore_portal.apps'))
print('portal apps:', apps)
assert apps, 'no portal apps are installed'
from dvue import hosting
from vtools.functions.error_detect import max_change_test
from dms_datastore import auto_screen
"
fi

# CARTO_API_KEY must be set in the App Service settings (get a key at
# https://carto.com/basemaps/apikey) or basemap tiles show CARTO's watermark.
# The active datastore cache stays on container-local disk; the published snapshot on the
# share (read-only for the portal) is what a fresh container restores.
export DMS_DATASTORE_UI_CACHE_ROOT="${DMS_DATASTORE_UI_CACHE_ROOT:-/tmp/dms_datastore_ui_cache}"
export PYTHONUNBUFFERED=1

exec python -m dms_datastore_portal serve \
  --config apps.yaml \
  --state-dir "$here/.portal_state" \
  --address 0.0.0.0 --port 80
