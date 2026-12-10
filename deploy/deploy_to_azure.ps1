<#
.SYNOPSIS
    Create (optionally) and deploy the DMS Datastore Portal web app.

.DESCRIPTION
    The portal runs as its own App Service, next to -- and independent of -- the existing
    apps. It uses the same container image, plan and Azure Files share as the production
    datastore app, but its own site, its own directory on the share and its own state, so
    nothing existing is modified.

      1. -CreateWebApp: creates the site (a "sitecontainers" Linux app on the shared plan)
         with the same container image, mount and settings as the source app. Registry
         credentials, the storage key and CARTO_API_KEY are read from Azure at run time and
         never printed or stored.
      2. Stages the portal, its plugins' sources and dvue from their git working trees
         (tracked + untracked-but-not-ignored files only, so data directories never upload)
         together with deploy/run_server.sh and deploy/apps.azure.yaml, and azcopy's them
         to <share>/<RemoteAppDir> (configuration and the start script).
      3. Builds the packages into a container image in the cloud (az acr build, deploy/Dockerfile.portal,
         derived from the datastore image), and points the site at it. The container then starts
         without installing anything: no PyPI, no GitHub, no per-start build. -NoImageBuild skips
         this and puts the site back on the datastore image, where run_server.sh installs everything
         from the share at every start (slow, but needs no registry build) -- the rollback path.
      4. -RestartApp: restarts the site and waits for /ready from a new container.

    Every environment-specific value is a parameter. Use -WhatIf first: it prints what
    would be created and does an azcopy dry run, and changes nothing.

.EXAMPLE
    ./deploy/deploy_to_azure.ps1 -CreateWebApp -WhatIf
    ./deploy/deploy_to_azure.ps1 -CreateWebApp -RestartApp
    ./deploy/deploy_to_azure.ps1 -RestartApp                    # code update: build image, restart
    ./deploy/deploy_to_azure.ps1 -RestartApp -NoImageBuild      # roll back to install-at-start
#>
[CmdletBinding()]
param(
    [string]$WebAppName = "deltadash",
    [string]$ResourceGroup = "dwrbdo_dash_rg",
    [string]$PlanName = "ASP-dwrbdodashrg-aa71",
    # An existing app whose container image, registry login, mount and settings are copied.
    [string]$SourceWebApp = "dwrbdodatastore",
    [string]$StorageAccountName = "dwrbdodashstore",
    [string]$FileShareName = "data",
    [string]$RemoteAppDir = "dms_datastore_portal",
    # The container registry that holds the images, and the repository the portal image goes to.
    [string]$AcrName = "dashcr",
    [string]$ImageRepo = "conda-dms_datastore_portal",
    # Directory that contains the sibling repositories (dvue, cdec_maps, dms_datastore_ui, ...).
    [string]$SourceRoot = (Split-Path -Parent (Split-Path -Parent (Split-Path -Parent $PSCommandPath))),
    [switch]$CreateWebApp,
    [switch]$CopyFiles = $true,
    [switch]$NoImageBuild,
    [switch]$RestartApp,
    [int]$SasExpiryMinutes = 30,
    [int]$WarmUpTimeoutMinutes = 20,
    [switch]$SkipWarmUp,
    [switch]$WhatIf
)

$ErrorActionPreference = "Stop"
$PortalRoot = Split-Path -Parent (Split-Path -Parent $PSCommandPath)
$SourceRoot = (Resolve-Path -LiteralPath $SourceRoot).Path

# Package -> local working tree. The sample plugin lives inside the portal repo.
$Sources = [ordered]@{
    "dvue"                 = Join-Path $SourceRoot "dvue"
    "cdec_maps"            = Join-Path $SourceRoot "cdec_maps"
    "dms_datastore_ui"     = Join-Path $SourceRoot "dms_datastore_ui"
    "d1641_compliance"     = Join-Path $SourceRoot "d1641_compliance"
    "dms_datastore_portal" = $PortalRoot
}
$SamplePlugin = Join-Path $PortalRoot "examples\portal_sample_plugin"
$SkipDirs = @(".git", "__pycache__", ".pytest_cache", "tests", "docs", "notebooks", "conda.recipe", ".vscode", ".github", "deploy", "examples")
# Package data that a repository's .gitignore excludes but the package needs at run time
# (dms_datastore_ui ignores **/*.csv, which hides its D-1641 regulation tables from git).
$ExtraData = @{ "dms_datastore_ui" = @("dms_datastore_ui\data") }

function Assert-Tools {
    foreach ($tool in "az", "azcopy", "git") {
        if (-not (Get-Command $tool -ErrorAction SilentlyContinue)) { throw "'$tool' not found on PATH." }
    }
}

function Get-AppSetting {
    # Reads one setting of the source app; returns $null when absent. Never printed.
    param([string]$Name)
    $v = az webapp config appsettings list -g $ResourceGroup -n $SourceWebApp --query "[?name=='$Name'].value | [0]" -o tsv
    if ($v) { return $v } else { return $null }
}

function Test-WebAppExists {
    $name = az webapp list -g $ResourceGroup --query "[?name=='$WebAppName'].name | [0]" -o tsv
    return [bool]$name
}

function New-PortalWebApp {
    $exists = Test-WebAppExists
    if ($exists) {
        Write-Host "==> Web app '$WebAppName' already exists; completing any missing configuration." -ForegroundColor Yellow
    }
    $image = az webapp sitecontainers list -g $ResourceGroup -n $SourceWebApp --query "[?isMain].image | [0]" -o tsv
    if (-not $image) { throw "Could not read the container image of '$SourceWebApp'." }
    $startup = "-d /home/data/$RemoteAppDir"
    Write-Host "==> Will create '$WebAppName' in '$ResourceGroup' on plan '$PlanName'" -ForegroundColor Cyan
    Write-Host "    container image : $image" -ForegroundColor DarkGray
    Write-Host "    startup command : $startup" -ForegroundColor DarkGray
    Write-Host "    mount           : $StorageAccountName/$FileShareName -> /home/data (same share as '$SourceWebApp')" -ForegroundColor DarkGray
    Write-Host "    settings        : web sockets on, always on, 1 worker, health /health, warm-up /ready" -ForegroundColor DarkGray
    if ($WhatIf) { Write-Host "==> -WhatIf: nothing created." -ForegroundColor Yellow; return }

    if (-not $exists) {
        az webapp create -g $ResourceGroup -p $PlanName -n $WebAppName --sitecontainers-app | Out-Null
    }

    $hasContainer = az webapp sitecontainers list -g $ResourceGroup -n $WebAppName --query "[0].name" -o tsv
    if (-not $hasContainer) {
        # Azure never returns the registry password from app settings, so read it from the
        # registry itself (admin login) at run time; it is not printed or stored.
        $user = Get-AppSetting "DOCKER_REGISTRY_SERVER_USERNAME"
        $registryUrl = Get-AppSetting "DOCKER_REGISTRY_SERVER_URL"
        $registry = ($registryUrl -replace '^https?://', '') -replace '\.azurecr\.io.*$', ''
        $pass = az acr credential show --name $registry --query "passwords[0].value" -o tsv
        if (-not ($user -and $pass)) { throw "Could not read registry credentials for '$registry' (is the ACR admin user enabled?)." }
        az webapp sitecontainers create -g $ResourceGroup -n $WebAppName --container-name main --image $image --is-main true `
            --startup-cmd $startup --registry-username $user --registry-password $pass | Out-Null
    }

    $hasMount = az webapp config storage-account list -g $ResourceGroup -n $WebAppName --query "[?name=='data'].name | [0]" -o tsv
    if (-not $hasMount) {
        $key = az storage account keys list -g $ResourceGroup --account-name $StorageAccountName --query "[0].value" -o tsv
        az webapp config storage-account add -g $ResourceGroup -n $WebAppName --custom-id data --storage-type AzureFiles `
            --account-name $StorageAccountName --share-name $FileShareName --access-key $key --mount-path /home/data | Out-Null
    }

    $settings = @(
        "WEBSITES_ENABLE_APP_SERVICE_STORAGE=false",
        "WEBSITE_WARMUP_PATH=/ready", "WEBSITE_WARMUP_STATUSES=200", "WEBSITES_CONTAINER_START_TIME_LIMIT=900",
        "WEBSITE_HEALTHCHECK_MAXPINGFAILURES=10"
    )
    $carto = Get-AppSetting "CARTO_API_KEY"
    if ($carto) { $settings += "CARTO_API_KEY=$carto" }
    az webapp config appsettings set -g $ResourceGroup -n $WebAppName --settings $settings | Out-Null

    $cfg = Join-Path ([System.IO.Path]::GetTempPath()) "portal-config-$WebAppName.json"
    Set-Content -LiteralPath $cfg -Value '{"healthCheckPath": "/health"}' -Encoding ascii
    try {
        az webapp config set -g $ResourceGroup -n $WebAppName --always-on true --web-sockets-enabled true --number-of-workers 1 | Out-Null
        az webapp config set -g $ResourceGroup -n $WebAppName --generic-configurations "@$cfg" | Out-Null
    }
    finally { Remove-Item -LiteralPath $cfg -ErrorAction SilentlyContinue }
    az webapp update -g $ResourceGroup -n $WebAppName --https-only true | Out-Null
    Write-Host "==> Created https://$WebAppName.azurewebsites.net (not started with code yet)." -ForegroundColor Green
}

function Copy-TrackedFiles {
    # git's own view of "what belongs to the project": tracked + untracked-not-ignored.
    param([string]$Repo, [string]$Dest)
    Push-Location $Repo
    try { $files = git ls-files --cached --others --exclude-standard } finally { Pop-Location }
    foreach ($rel in $files) {
        $top = ($rel -split '[\\/]')[0]
        if ($SkipDirs -contains $top -and ($rel -match '[\\/]')) { continue }
        $src = Join-Path $Repo $rel
        if (-not (Test-Path -LiteralPath $src -PathType Leaf)) { continue }
        $dst = Join-Path $Dest $rel
        New-Item -ItemType Directory -Force (Split-Path -Parent $dst) | Out-Null
        Copy-Item -LiteralPath $src -Destination $dst
    }
}

function New-Staging {
    $stage = Join-Path ([System.IO.Path]::GetTempPath()) ("portal-stage-" + [guid]::NewGuid().ToString("N").Substring(0, 8))
    New-Item -ItemType Directory -Path $stage | Out-Null
    foreach ($pkg in $Sources.Keys) {
        $repo = $Sources[$pkg]
        if (-not (Test-Path -LiteralPath $repo)) { Write-Warning "Skipping ${pkg}: $repo not found"; continue }
        $branch = git -C $repo branch --show-current
        Write-Host ("==> Staging {0,-22} {1}  [{2}]" -f $pkg, $repo, $branch) -ForegroundColor Cyan
        Copy-TrackedFiles -Repo $repo -Dest (Join-Path $stage "src\$pkg")
        foreach ($rel in @($ExtraData[$pkg])) {
            if (-not $rel) { continue }
            $from = Join-Path $repo $rel
            if (Test-Path -LiteralPath $from) {
                $to = Join-Path $stage "src\$pkg\$rel"
                New-Item -ItemType Directory -Force $to | Out-Null
                Copy-Item -Path (Join-Path $from "*") -Destination $to -Recurse -Force
                Write-Host "    + package data $rel (not tracked by git)" -ForegroundColor DarkGray
            }
            else { Write-Warning "Package data $rel not found in $repo" }
        }
    }
    if (Test-Path -LiteralPath $SamplePlugin) {
        Write-Host "==> Staging portal_sample_plugin" -ForegroundColor Cyan
        Copy-Item -LiteralPath $SamplePlugin -Destination (Join-Path $stage "src\portal_sample_plugin") -Recurse
        Get-ChildItem (Join-Path $stage "src\portal_sample_plugin") -Recurse -Force -Directory |
            Where-Object { $_.Name -in "__pycache__", "portal_sample.egg-info" } | Remove-Item -Recurse -Force
    }
    Copy-Item (Join-Path $PortalRoot "deploy\run_server.sh") (Join-Path $stage "run_server.sh")
    Copy-Item (Join-Path $PortalRoot "deploy\apps.azure.yaml") (Join-Path $stage "apps.yaml")
    Copy-Item (Join-Path $PortalRoot "deploy\logo.png") (Join-Path $stage "logo.png")
    return $stage
}

function Copy-ToShare {
    param([string]$Stage)
    Write-Host "==> Generating a short-lived SAS token (no secrets stored on disk)..." -ForegroundColor Cyan
    $expiry = (Get-Date).ToUniversalTime().AddMinutes($SasExpiryMinutes).ToString("yyyy-MM-ddTHH:mm:ssZ")
    $sas = az storage share generate-sas --account-name $StorageAccountName --name $FileShareName --permissions rcwl --expiry $expiry --https-only --output tsv
    if (-not $sas) { throw "Could not create a SAS token for '$StorageAccountName'. Run 'az login' with access to it." }
    $url = "https://$StorageAccountName.file.core.windows.net/$FileShareName/$RemoteAppDir/?$sas"
    $env:AZCOPY_CRED_TYPE = "Anonymous"
    try {
        $azcopyArgs = @("copy", "$Stage\*", $url, "--overwrite=true", "--recursive", "--check-length=true", "--log-level=INFO")
        if ($WhatIf) { $azcopyArgs += "--dry-run" }
        Write-Host "==> Copying staged files -> share:$RemoteAppDir ..." -ForegroundColor Cyan
        & azcopy @azcopyArgs
        if ($LASTEXITCODE -ne 0) { throw "azcopy exited with code $LASTEXITCODE" }
    }
    finally { Remove-Item Env:\AZCOPY_CRED_TYPE -ErrorAction SilentlyContinue }
}

function Get-AppUrl { "https://$WebAppName.azurewebsites.net" }

function Invoke-Probe {
    param([string]$Path, [string]$UserAgent = "deploy-warmup")
    $out = @(& curl.exe -s -m 60 -A $UserAgent -w "`n%{http_code}" "$(Get-AppUrl)$Path" 2>$null)
    $code = 0
    if ($out.Count -gt 0) { [void][int]::TryParse([string]$out[-1], [ref]$code) }
    $body = if ($out.Count -gt 1) { ($out[0..($out.Count - 2)] -join "`n") } else { "" }
    return @{ Code = $code; Body = $body }
}

function Get-BootToken {
    # "boot=<epoch>" from /health: identifies the running server process.
    $r = Invoke-Probe "/health"
    if ($r.Body -match 'boot=(\d+)') { return $Matches[1] }
    return $null
}

function Wait-ForReady {
    param([string]$OldBoot)
    $started = Get-Date
    $deadline = $started.AddMinutes($WarmUpTimeoutMinutes)
    $last = ""
    Write-Host "==> Waiting for /ready from a NEW container (up to $WarmUpTimeoutMinutes min)..." -ForegroundColor Cyan
    while ((Get-Date) -lt $deadline) {
        $r = Invoke-Probe "/ready"
        $elapsed = ((Get-Date) - $started).TotalSeconds
        # The old container can keep answering for a while after the restart is issued: its boot
        # token is not a deployed app, however ready it says it is.
        $stillOld = $OldBoot -and $r.Body -match "boot=$OldBoot\b"
        if ($r.Code -eq 200 -and -not $stillOld) { Write-Host ("==> Ready after {0:N0}s: {1}" -f $elapsed, $r.Body.Trim()) -ForegroundColor Green; return }
        $state = if ($r.Code -eq 0) { "not reachable yet" } elseif ($stillOld) { "old container (boot=$OldBoot) still answering" } else { "HTTP $($r.Code): $($r.Body.Trim())" }
        if ($state -ne $last) { Write-Host ("    [{0,4:N0}s] {1}" -f $elapsed, $state) -ForegroundColor DarkGray; $last = $state }
        Start-Sleep -Seconds 10
    }
    throw "Timed out after $WarmUpTimeoutMinutes minutes waiting for /ready."
}

function Set-SiteImage {
    param([string]$Image)
    Write-Host "==> Site '$WebAppName' container image -> $Image" -ForegroundColor Cyan
    az webapp sitecontainers update -g $ResourceGroup -n $WebAppName --container-name main --image $Image | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "Could not set the container image of '$WebAppName'." }
}

function Publish-Image {
    # Build the portal image in the registry (no local Docker needed) from the staging tree, then use it.
    param([string]$Stage)
    $tag = (Get-Date).ToString("yyyyMMdd-HHmmss")
    $login = "$AcrName.azurecr.io"
    # A Dockerfile with Windows line endings can break line continuations: always write it with LF.
    $text = (Get-Content -LiteralPath (Join-Path $PortalRoot "deploy\Dockerfile.portal") -Raw) -replace "`r`n", "`n"
    [IO.File]::WriteAllText((Join-Path $Stage "Dockerfile.portal"), $text, (New-Object System.Text.UTF8Encoding($false)))
    if ($WhatIf) {
        Write-Host "==> -WhatIf: would run 'az acr build' for ${login}/${ImageRepo}:$tag and point '$WebAppName' at it." -ForegroundColor Yellow
        return
    }
    Write-Host "==> Building ${login}/${ImageRepo}:$tag in the registry (a few minutes)..." -ForegroundColor Cyan
    # --no-logs: the CLI still waits for the build, but does not stream its log, which crashes the CLI on
    # Unicode progress characters under a Windows code page (and a crashed stream orphans the build).
    az acr build -r $AcrName -t "${ImageRepo}:$tag" -t "${ImageRepo}:latest" -f (Join-Path $Stage "Dockerfile.portal") `
        --build-arg "BUILD_ID=$tag" --no-logs $Stage -o none 2>$null
    $buildExit = $LASTEXITCODE
    # Trust the registry, not the exit code: the image either exists with this tag or it does not.
    $found = az acr repository show-tags -n $AcrName --repository $ImageRepo --query "[?@=='$tag'] | [0]" -o tsv 2>$null
    if ($buildExit -ne 0 -or $found -ne $tag) {
        Write-Host "    the build did not produce ${ImageRepo}:$tag (exit code $buildExit); last registry runs:" -ForegroundColor Yellow
        az acr task list-runs -r $AcrName --top 3 --query "[].{run:runId,status:status,start:startTime}" -o table 2>&1 | ForEach-Object { Write-Host "    $_" }
        throw "Image build failed; the site was not changed. Read the log with: az acr task logs -r $AcrName"
    }
    Write-Host "    built ${ImageRepo}:$tag" -ForegroundColor DarkGray
    Set-SiteImage "${login}/${ImageRepo}:$tag"
}

function Use-SourceImage {
    # Rollback / no-build mode: the datastore image, where run_server.sh installs everything at start.
    $image = az webapp sitecontainers list -g $ResourceGroup -n $SourceWebApp --query "[?isMain].image | [0]" -o tsv
    if (-not $image) { throw "Could not read the container image of '$SourceWebApp'." }
    if ($WhatIf) { Write-Host "==> -WhatIf: would put '$WebAppName' back on $image." -ForegroundColor Yellow; return }
    Set-SiteImage $image
}

Assert-Tools
if ($CreateWebApp) { New-PortalWebApp }

if ($CopyFiles -or -not $NoImageBuild) {
    $stage = New-Staging
    try {
        if ($CopyFiles) { Copy-ToShare -Stage $stage }
        if ($NoImageBuild) { Use-SourceImage } else { Publish-Image -Stage $stage }
    }
    finally { Remove-Item -LiteralPath $stage -Recurse -Force -ErrorAction SilentlyContinue }
}
elseif ($NoImageBuild) { Use-SourceImage }

if ($RestartApp -and -not $WhatIf) {
    # One restart per deploy: stop/start once (config writes above ran before the first start).
    $oldBoot = if ($SkipWarmUp) { $null } else { Get-BootToken }
    Write-Host "==> Restarting '$WebAppName'..." -ForegroundColor Cyan
    az webapp stop -g $ResourceGroup -n $WebAppName | Out-Null
    az webapp start -g $ResourceGroup -n $WebAppName | Out-Null
    if (-not $SkipWarmUp) {
        Wait-ForReady -OldBoot $oldBoot
        $r = Invoke-Probe "/" "Mozilla/5.0 (deploy warm-up ping)"
        Write-Host "==> GET / -> HTTP $($r.Code)  $(Get-AppUrl)" -ForegroundColor Green
    }
}
elseif ($RestartApp) { Write-Host "==> Skipping restart (-WhatIf)." -ForegroundColor Yellow }
