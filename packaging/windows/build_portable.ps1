param(
    [string]$PythonSource = $env:EDA_FIXER_PYTHON_SOURCE,
    [int]$SmokePort = 8799
)

$ErrorActionPreference = "Stop"
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$BuildDir = Join-Path $RepoRoot "build-windows\Release"
$DistParent = Join-Path $RepoRoot "dist"
$DistRoot = Join-Path $DistParent "EDA-AI-Fixer"
$BinDir = Join-Path $DistRoot "bin"
$WebDir = Join-Path $DistRoot "web"
$ScriptsDir = Join-Path $DistRoot "scripts"
$ContractsDir = Join-Path $DistRoot "contracts"
$AssetsDir = Join-Path $DistRoot "assets"
$RuntimeRoot = Join-Path $DistRoot "runtime\python"

if (-not $PythonSource) {
    $pythonCommand = Get-Command python.exe -ErrorAction Stop
    $PythonSource = Split-Path $pythonCommand.Source -Parent
}

$PythonSource = (Resolve-Path -LiteralPath $PythonSource).Path
if (-not (Test-Path -LiteralPath (Join-Path $PythonSource "Lib\os.py"))) {
    throw "Invalid Python source directory: $PythonSource"
}

$runtimeExecutables = @(
    "eda-fixer",
    "context",
    "detect",
    "inspect",
    "set_value",
    "rename_designator",
    "propose",
    "decide",
    "plan",
    "approve",
    "apply_plan",
    "safe_run",
    "run",
    "resume",
    "fix",
    "snapshot",
    "visual_capture"
)

foreach ($name in $runtimeExecutables) {
    $path = Join-Path $BuildDir "$name.exe"
    if (-not (Test-Path -LiteralPath $path)) {
        throw "Build artifact missing: $path"
    }
}

$launcherSource = Join-Path $BuildDir "EDA-AI-Fixer.exe"
if (-not (Test-Path -LiteralPath $launcherSource)) {
    throw "Launcher missing: $launcherSource"
}

$distParentFull = [IO.Path]::GetFullPath($DistParent).TrimEnd('\')
$distRootFull = [IO.Path]::GetFullPath($DistRoot).TrimEnd('\')
if (-not $distRootFull.StartsWith(
        $distParentFull + '\',
        [StringComparison]::OrdinalIgnoreCase)) {
    throw "Refusing to clean unexpected dist path: $DistRoot"
}

if (Test-Path -LiteralPath $DistRoot) {
    Remove-Item -LiteralPath $DistRoot -Recurse -Force
}

foreach ($directory in @(
    $DistRoot,
    $BinDir,
    $WebDir,
    $ScriptsDir,
    $ContractsDir,
    $AssetsDir,
    $RuntimeRoot
)) {
    New-Item -ItemType Directory -Force -Path $directory | Out-Null
}

Copy-Item -LiteralPath $launcherSource `
    -Destination (Join-Path $DistRoot "EDA-AI-Fixer.exe") -Force

foreach ($name in $runtimeExecutables) {
    Copy-Item -LiteralPath (Join-Path $BuildDir "$name.exe") `
        -Destination (Join-Path $BinDir "$name.exe") -Force
}

$webFiles = @(
    "server.py",
    "studio_drop.py",
    "studio.html",
    "studio-cover.svg",
    "studio-icon.svg",
    "index.html"
)
foreach ($name in $webFiles) {
    $source = Join-Path (Join-Path $RepoRoot "web") $name
    if (Test-Path -LiteralPath $source) {
        Copy-Item -LiteralPath $source `
            -Destination (Join-Path $WebDir $name) -Force
    }
}

Get-ChildItem -LiteralPath (Join-Path $RepoRoot "scripts") `
    -Filter "*.py" -File |
    Copy-Item -Destination $ScriptsDir -Force

$contractsSource = Join-Path $RepoRoot "contracts"
if (Test-Path -LiteralPath $contractsSource) {
    Get-ChildItem -LiteralPath $contractsSource -File |
        Copy-Item -Destination $ContractsDir -Force
}

$iconSource = Join-Path (Join-Path $RepoRoot "desktop") "EDA-AI-Fixer.ico"
if (Test-Path -LiteralPath $iconSource) {
    Copy-Item -LiteralPath $iconSource `
        -Destination (Join-Path $AssetsDir "EDA-AI-Fixer.ico") -Force
}

foreach ($name in @(
    "models.example.json",
    "rules.example.json",
    "device-semantics.example.json"
)) {
    $source = Join-Path $RepoRoot $name
    if (-not (Test-Path -LiteralPath $source)) {
        throw "Configuration template missing: $source"
    }
    Copy-Item -LiteralPath $source `
        -Destination (Join-Path $DistRoot $name) -Force
}

  $versionSource = Join-Path $RepoRoot "VERSION"
  if (-not (Test-Path -LiteralPath $versionSource)) {
      throw "VERSION file missing: $versionSource"
  }
  Copy-Item -LiteralPath $versionSource `
      -Destination (Join-Path $DistRoot "VERSION") -Force

Copy-Item -LiteralPath (Join-Path $RepoRoot "models.example.json") `
    -Destination (Join-Path $DistRoot "models.json") -Force
Copy-Item -LiteralPath (Join-Path $RepoRoot "rules.example.json") `
    -Destination (Join-Path $DistRoot "rules.json") -Force
Copy-Item -LiteralPath (Join-Path $RepoRoot "device-semantics.example.json") `
    -Destination (Join-Path $DistRoot "device-semantics.json") -Force

foreach ($name in @("README.md", "LICENSE")) {
    $source = Join-Path $RepoRoot $name
    if (Test-Path -LiteralPath $source) {
        Copy-Item -LiteralPath $source `
            -Destination (Join-Path $DistRoot $name) -Force
    }
}

Get-ChildItem -LiteralPath $PythonSource -File |
    Where-Object {
        $_.Name -match "^(python|vcruntime|msvcp).*\.(exe|dll)$" -or
        $_.Name -eq "LICENSE.txt"
    } |
    Copy-Item -Destination $RuntimeRoot -Force

Copy-Item -LiteralPath (Join-Path $PythonSource "DLLs") `
    -Destination (Join-Path $RuntimeRoot "DLLs") -Recurse -Force

$excludedDirs = @(
    "site-packages",
    "test",
    "tests",
    "idlelib",
    "tkinter",
    "turtledemo",
    "ensurepip",
    "venv",
    "lib2to3"
)

$robocopyArgs = @(
    (Join-Path $PythonSource "Lib"),
    (Join-Path $RuntimeRoot "Lib"),
    "/E",
    "/XF", "*.pyc",
    "/NFL", "/NDL", "/NJH", "/NJS", "/NP"
)
foreach ($name in $excludedDirs) {
    $robocopyArgs += "/XD"
    $robocopyArgs += (Join-Path (Join-Path $PythonSource "Lib") $name)
}

& robocopy @robocopyArgs | Out-Null
if ($LASTEXITCODE -ge 8) {
    throw "robocopy failed while copying Python Lib"
}

$runtimePython = Join-Path $RuntimeRoot "python.exe"
$prefixText = & $runtimePython -I -c "import sys,sqlite3,ssl,ctypes,hashlib,json,tempfile; print(sys.prefix)"
if ($LASTEXITCODE -ne 0) {
    throw "Copied Python runtime failed import smoke test"
}
$prefixValue = ($prefixText | Select-Object -Last 1).Trim()
$expectedPrefix = [IO.Path]::GetFullPath($RuntimeRoot).TrimEnd('\')
$actualPrefix = [IO.Path]::GetFullPath($prefixValue).TrimEnd('\')

Write-Output "python_prefix=$prefixValue"
if (-not $actualPrefix.Equals(
        $expectedPrefix,
        [StringComparison]::OrdinalIgnoreCase)) {
    throw "Copied Python runtime is not isolated: expected $expectedPrefix, got $actualPrefix"
}

& $runtimePython (Join-Path $ScriptsDir "detect_all.py") --help | Out-Null
if ($LASTEXITCODE -ne 0) {
    throw "Packaged detect_all.py --help failed"
}

$launcher = Join-Path $DistRoot "EDA-AI-Fixer.exe"
Write-Output "=== doctor ==="
& $launcher doctor
if ($LASTEXITCODE -ne 0) {
    throw "Packaged launcher doctor failed"
}

Write-Output "=== studio smoke test ==="
$serverProcess = Start-Process -FilePath $launcher `
    -ArgumentList @("studio", "--no-browser", "--port", "$SmokePort") `
    -PassThru -WindowStyle Hidden

try {
    $ready = $false
    for ($attempt = 0; $attempt -lt 60; $attempt++) {
        if ($serverProcess.HasExited) {
            break
        }
        try {
            $health = Invoke-WebRequest -UseBasicParsing `
                -Uri "http://127.0.0.1:$SmokePort/api/health" `
                -TimeoutSec 2
            if ($health.StatusCode -eq 200) {
                $ready = $true
                break
            }
        } catch {
            Start-Sleep -Milliseconds 500
        }
    }

    if (-not $ready) {
        throw "Packaged Studio health check failed on port $SmokePort"
    }

    $studio = Invoke-WebRequest -UseBasicParsing `
        -Uri "http://127.0.0.1:$SmokePort/studio" `
        -TimeoutSec 5
    if ($studio.StatusCode -ne 200) {
        throw "Packaged Studio page returned $($studio.StatusCode)"
    }

    Write-Output "studio_smoke=passed"
} finally {
    if ($serverProcess -and -not $serverProcess.HasExited) {
        & taskkill /PID $serverProcess.Id /T /F | Out-Null
    }
}

$zipPath = Join-Path $DistParent "EDA-AI-Fixer-portable.zip"
if (Test-Path -LiteralPath $zipPath) {
    Remove-Item -LiteralPath $zipPath -Force
}
Compress-Archive -Path (Join-Path $DistRoot "*") `
    -DestinationPath $zipPath -CompressionLevel Optimal

$files = Get-ChildItem -LiteralPath $DistRoot -Recurse -File
$totalBytes = ($files | Measure-Object -Property Length -Sum).Sum

Write-Output "portable_root=$DistRoot"
Write-Output "portable_zip=$zipPath"
Write-Output "file_count=$($files.Count)"
Write-Output "total_mb=$([Math]::Round($totalBytes / 1MB, 2))"
