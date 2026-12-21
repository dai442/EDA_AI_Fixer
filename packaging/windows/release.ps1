param(
    [string]$PythonSource = $env:EDA_FIXER_PYTHON_SOURCE,
    [string]$Iscc = $env:EDA_FIXER_ISCC,
    [int]$SmokePort = 8799,
    [string]$WebView2Dir = $env:EDA_FIXER_WEBVIEW2_DIR,
    [switch]$SkipWindowsTests,
    [switch]$SkipInstaller,
    [string]$MinimumUpdateVersion = "0.2.0"
)

$ErrorActionPreference = "Stop"

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$BuildDir = Join-Path $RepoRoot "build-windows"
$ReleaseDir = Join-Path $BuildDir "Release"
$PortableScript = Join-Path $PSScriptRoot "build_portable.ps1"
$InstallerScript = Join-Path $PSScriptRoot "build_installer.ps1"

if (-not $WebView2Dir) {
    $WebView2Dir = "D:\deps\webview2"
}
$WebView2Script = Join-Path $PSScriptRoot "ensure_webview2.ps1"

if (-not $PythonSource) {
    $pythonCommand = Get-Command python.exe -ErrorAction Stop
    $PythonSource = Split-Path $pythonCommand.Source -Parent
}
$PythonSource = (Resolve-Path -LiteralPath $PythonSource).Path
$PythonExe = Join-Path $PythonSource "python.exe"

if (-not (Test-Path -LiteralPath $PythonExe)) {
    throw "python.exe not found: $PythonExe"
}

$Cmake = Join-Path $PythonSource "Scripts\cmake.exe"
if (-not (Test-Path -LiteralPath $Cmake)) {
    $cmakeCommand = Get-Command cmake.exe -ErrorAction SilentlyContinue
    if ($cmakeCommand) {
        $Cmake = $cmakeCommand.Source
    }
}
if (-not $Cmake -or -not (Test-Path -LiteralPath $Cmake)) {
    throw "cmake.exe not found"
}

$Ctest = Join-Path (Split-Path $Cmake -Parent) "ctest.exe"
if (-not (Test-Path -LiteralPath $Ctest)) {
    $ctestCommand = Get-Command ctest.exe -ErrorAction SilentlyContinue
    if ($ctestCommand) {
        $Ctest = $ctestCommand.Source
    }
}
if (-not $Ctest -or -not (Test-Path -LiteralPath $Ctest)) {
    throw "ctest.exe not found"
}

Write-Output "=== Windows CMake configure ==="
Write-Output "=== WebView2 SDK ==="
& $WebView2Script -Destination $WebView2Dir

& $Cmake -S $RepoRoot -B $BuildDir `
    -G "Visual Studio 18 2026" -A x64 `
    "-DOPENSSL_ROOT_DIR=D:/deps/openssl-3.5.10" `
    "-DCMAKE_PREFIX_PATH=D:/deps/openssl-3.5.10" `
    "-DOPENSSL_USE_STATIC_LIBS=TRUE" `
    "-DOPENSSL_MSVC_STATIC_RT=TRUE" `
    "-DCMAKE_MSVC_RUNTIME_LIBRARY=MultiThreaded" `
    "-DEDA_FIXER_WEBVIEW2_DIR=$WebView2Dir" `
    "-DPython3_EXECUTABLE=$PythonExe"

if ($LASTEXITCODE -ne 0) {
    throw "Windows CMake configure failed: $LASTEXITCODE"
}

Write-Output "=== Windows build ==="
& $Cmake --build $BuildDir --config Release --parallel 8
if ($LASTEXITCODE -ne 0) {
    throw "Windows build failed: $LASTEXITCODE"
}

$Launcher = Join-Path $ReleaseDir "EDA-AI-Fixer.exe"
$Cli = Join-Path $ReleaseDir "eda-fixer.exe"
if (-not (Test-Path -LiteralPath $Launcher)) {
    throw "Launcher was not built: $Launcher"
}
if (-not (Test-Path -LiteralPath $Cli)) {
    throw "CLI was not built: $Cli"
}

if (-not $SkipWindowsTests) {
    Write-Output "=== Windows CTest ==="
    & $Ctest --test-dir $BuildDir -C Release --parallel 8 `
        --output-on-failure
    if ($LASTEXITCODE -ne 0) {
        throw "Windows CTest failed: $LASTEXITCODE"
    }
}

Write-Output "=== portable package ==="
& $PortableScript -PythonSource $PythonSource -SmokePort $SmokePort

if (-not $SkipInstaller) {
    Write-Output "=== installer package ==="
    $installerArgs = @{
        SmokeTest = $true
    }
    if ($Iscc) {
        $installerArgs["Iscc"] = $Iscc
    }
    & $InstallerScript @installerArgs
}

  $UpdateManifest = Join-Path $RepoRoot "dist\latest.json"
  if (-not $SkipInstaller) {
      Write-Output "=== update manifest ==="
      & $PythonExe (Join-Path $RepoRoot "scripts\generate_update_manifest.py") `
          --root $RepoRoot `
          --dist (Join-Path $RepoRoot "dist") `
          --minimum-version $MinimumUpdateVersion
      if ($LASTEXITCODE -ne 0) {
          throw "Update manifest generation failed: $LASTEXITCODE"
      }
  }

$PortableRoot = Join-Path $RepoRoot "dist\EDA-AI-Fixer"
$PortableZip = Join-Path $RepoRoot "dist\EDA-AI-Fixer-portable.zip"
$Installer = Join-Path $RepoRoot "dist\EDA-AI-Fixer-Setup.exe"

Write-Output "=== release complete ==="
Write-Output "portable_root=$PortableRoot"
Write-Output "portable_zip=$PortableZip"
Write-Output "installer=$Installer"
if (Test-Path -LiteralPath $UpdateManifest) {
    Write-Output "update_manifest=$UpdateManifest"
}
