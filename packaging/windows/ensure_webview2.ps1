param(
    [string]$Destination = "D:\deps\webview2",
    [string]$Version = ""
)

$ErrorActionPreference = "Stop"
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$HeaderPath = Join-Path $Destination "include\WebView2.h"
$LibraryPath = Join-Path $Destination "lib\x64\WebView2LoaderStatic.lib"

if ((Test-Path -LiteralPath $HeaderPath) -and (Test-Path -LiteralPath $LibraryPath)) {
    $VersionFile = Join-Path $Destination "VERSION.txt"
    if (Test-Path -LiteralPath $VersionFile) {
        $InstalledVersion = (Get-Content -LiteralPath $VersionFile -Raw).Trim()
        Write-Output "webview2_sdk=$Destination version=$InstalledVersion"
    } else {
        Write-Output "webview2_sdk=$Destination"
    }
    exit 0
}

if (-not $Version) {
    $IndexUrl = "https://api.nuget.org/v3-flatcontainer/microsoft.web.webview2/index.json"
    $Index = Invoke-RestMethod -Uri $IndexUrl -UseBasicParsing
    $Stable = @($Index.versions | Where-Object { $_ -notmatch "-" })
    if ($Stable.Count -eq 0) {
        throw "No stable Microsoft.Web.WebView2 package version found."
    }
    $Version = $Stable[-1]
}

$TempRoot = Join-Path $env:TEMP ("webview2-sdk-" + [Guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Force -Path $TempRoot | Out-Null

try {
    $PackagePath = Join-Path $TempRoot "microsoft.web.webview2.zip"
    $PackageUrl = "https://api.nuget.org/v3-flatcontainer/microsoft.web.webview2/$Version/microsoft.web.webview2.$Version.nupkg"
    Write-Output "=== download WebView2 SDK $Version ==="
    Invoke-WebRequest -Uri $PackageUrl -OutFile $PackagePath -UseBasicParsing

    $ExtractRoot = Join-Path $TempRoot "package"
    Expand-Archive -LiteralPath $PackagePath -DestinationPath $ExtractRoot -Force

    $HeaderSource = Get-ChildItem -LiteralPath $ExtractRoot -Recurse -Filter "WebView2.h" -File | Where-Object { $_.FullName -match "build[\\/]native[\\/]include" } | Select-Object -First 1
    if (-not $HeaderSource) {
        throw "WebView2.h not found in NuGet package."
    }

    $LibrarySource = Get-ChildItem -LiteralPath $ExtractRoot -Recurse -Filter "WebView2LoaderStatic.lib" -File | Where-Object { $_.FullName -match "[\\/]x64[\\/]" } | Select-Object -First 1
    if (-not $LibrarySource) {
        throw "x64 WebView2LoaderStatic.lib not found in NuGet package."
    }

    $IncludeDestination = Join-Path $Destination "include"
    $LibraryDestination = Join-Path $Destination "lib\x64"
    New-Item -ItemType Directory -Force -Path $IncludeDestination | Out-Null
    New-Item -ItemType Directory -Force -Path $LibraryDestination | Out-Null

    Copy-Item -Path (Join-Path $HeaderSource.DirectoryName "*") -Destination $IncludeDestination -Recurse -Force
    Copy-Item -LiteralPath $LibrarySource.FullName -Destination $LibraryDestination -Force
    Set-Content -LiteralPath (Join-Path $Destination "VERSION.txt") -Value $Version -Encoding ASCII

    Write-Output "webview2_sdk=$Destination version=$Version"
}
finally {
    Remove-Item -LiteralPath $TempRoot -Recurse -Force -ErrorAction SilentlyContinue
}
