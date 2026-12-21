param(
    [string]$Iscc = "",
    [switch]$SmokeTest
)

$ErrorActionPreference = "Stop"
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$IssPath = Join-Path $PSScriptRoot "EDA-AI-Fixer.iss"
$SetupPath = Join-Path (Join-Path $RepoRoot "dist") "EDA-AI-Fixer-Setup.exe"
$AppVersion = (Get-Content -LiteralPath (Join-Path $RepoRoot "VERSION") -Raw).Trim()
$VersionParts = $AppVersion -split '[.+-]'
if ($VersionParts.Count -lt 3) {
    throw "Invalid VERSION file: $AppVersion"
}
$VersionInfoVersion = "$($VersionParts[0]).$($VersionParts[1]).$($VersionParts[2]).0"

if (-not $Iscc) {
    $candidates = @(
        (Join-Path $env:LOCALAPPDATA "Programs\Inno Setup 6\ISCC.exe"),
        "C:\Program Files (x86)\Inno Setup 6\ISCC.exe",
        "C:\Program Files\Inno Setup 6\ISCC.exe"
    )
    $Iscc = $candidates |
        Where-Object { $_ -and (Test-Path -LiteralPath $_) } |
        Select-Object -First 1
}

if (-not $Iscc -or -not (Test-Path -LiteralPath $Iscc)) {
    throw "ISCC.exe not found. Install Inno Setup first."
}
if (-not (Test-Path -LiteralPath (Join-Path $RepoRoot "dist\EDA-AI-Fixer\EDA-AI-Fixer.exe"))) {
    throw "Portable package missing; run build_portable.ps1 first."
}

Write-Output "=== compiling installer ==="
& $Iscc "/DMyAppVersion=$AppVersion" "/DMyAppVersionNumeric=$VersionInfoVersion" $IssPath
if ($LASTEXITCODE -ne 0) {
    throw "Inno Setup compile failed: $LASTEXITCODE"
}
if (-not (Test-Path -LiteralPath $SetupPath)) {
    throw "Installer was not produced: $SetupPath"
}

$setupInfo = Get-Item -LiteralPath $SetupPath
Write-Output "setup=$($setupInfo.FullName)"
Write-Output "setup_mb=$([Math]::Round($setupInfo.Length / 1MB, 2))"

if ($SmokeTest) {
    $smokeRoot = Join-Path $env:TEMP (
        "eda-fixer-install-smoke-" + [Guid]::NewGuid().ToString("N")
    )

    Write-Output "=== silent install smoke ==="
    $install = Start-Process -FilePath $SetupPath -ArgumentList @(
        "/VERYSILENT",
        "/SUPPRESSMSGBOXES",
        "/NORESTART",
        "/NOICONS",
        "/DIR=$smokeRoot"
    ) -Wait -PassThru

    if ($install.ExitCode -ne 0) {
        throw "Silent installer failed: $($install.ExitCode)"
    }

    $installedLauncher = Join-Path $smokeRoot "EDA-AI-Fixer.exe"
    if (-not (Test-Path -LiteralPath $installedLauncher)) {
        throw "Installed launcher missing: $installedLauncher"
    }

    & $installedLauncher doctor
    if ($LASTEXITCODE -ne 0) {
        throw "Installed launcher doctor failed"
    }

    $uninstaller = Join-Path $smokeRoot "unins000.exe"
    if (-not (Test-Path -LiteralPath $uninstaller)) {
        throw "Uninstaller missing: $uninstaller"
    }

    $uninstall = Start-Process -FilePath $uninstaller -ArgumentList @(
        "/VERYSILENT",
        "/SUPPRESSMSGBOXES",
        "/NORESTART"
    ) -Wait -PassThru
    if ($uninstall.ExitCode -ne 0) {
        throw "Silent uninstall failed: $($uninstall.ExitCode)"
    }

    Start-Sleep -Seconds 1
    if (Test-Path -LiteralPath $installedLauncher) {
        throw "Installed launcher remained after uninstall"
    }

    Write-Output "installer_smoke=passed"
}
