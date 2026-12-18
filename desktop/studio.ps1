param(
    [switch]$Replay
)

$ErrorActionPreference = "Stop"

function Show-StudioError {
    param([string]$Message)
    try {
        Add-Type -AssemblyName PresentationFramework
        [System.Windows.MessageBox]::Show(
            $Message,
            "EDA AI Fixer Studio",
            "OK",
            "Error"
        ) | Out-Null
    } catch {
        Write-Error $Message
    }
}

try {
    $wsl = (Get-Command wsl.exe -ErrorAction Stop).Source
    $startOutput = & $wsl bash -lc "cd ~/EDA_AI_Fixer && ./web/start.sh" 2>&1
    $startExit = $LASTEXITCODE
    if ($startExit -ne 0) {
        throw ("无法启动 Studio 服务：" + [Environment]::NewLine + ($startOutput | Out-String))
    }

    $port = "8787"
    if ($env:EDA_WEB_PORT) {
        $port = $env:EDA_WEB_PORT
    }
    $healthUrl = "http://127.0.0.1:$port/api/health"
    $ready = $false
    for ($attempt = 0; $attempt -lt 60; $attempt++) {
        try {
            $response = Invoke-WebRequest -UseBasicParsing -Uri $healthUrl -TimeoutSec 2
            if ($response.StatusCode -eq 200) {
                $ready = $true
                break
            }
        } catch {
            Start-Sleep -Milliseconds 500
        }
    }
    if (-not $ready) {
        throw "Studio 服务健康检查超时：$healthUrl"
    }

    $url = "http://127.0.0.1:$port/studio?demo=1"
    if ($env:EDA_WEB_TOKEN) {
        $encoded = [System.Uri]::EscapeDataString($env:EDA_WEB_TOKEN)
        $url = $url + "&token=" + $encoded
    }

    if ($Replay) {
        $latestOutput = & $wsl bash -lc "cd ~/EDA_AI_Fixer && python3 scripts/latest_detect_job.py" 2>&1
        $latestExit = $LASTEXITCODE
        $latestJob = ($latestOutput | Out-String).Trim()
        if ($latestExit -eq 0 -and $latestJob) {
            $url = $url + "&replayJob=" + [System.Uri]::EscapeDataString($latestJob)
        }
    }


    $programFiles = [Environment]::GetFolderPath("ProgramFiles")
    $programFilesX86 = [Environment]::GetFolderPath("ProgramFilesX86")
    $localAppData = $env:LOCALAPPDATA
    $candidates = @()
    if ($programFiles) {
        $candidates += Join-Path $programFiles "Microsoft\Edge\Application\msedge.exe"
        $candidates += Join-Path $programFiles "Google\Chrome\Application\chrome.exe"
    }
    if ($programFilesX86) {
        $candidates += Join-Path $programFilesX86 "Microsoft\Edge\Application\msedge.exe"
        $candidates += Join-Path $programFilesX86 "Google\Chrome\Application\chrome.exe"
    }
    if ($localAppData) {
        $candidates += Join-Path $localAppData "Microsoft\Edge\Application\msedge.exe"
        $candidates += Join-Path $localAppData "Google\Chrome\Application\chrome.exe"
    }
    $browser = $candidates | Where-Object { $_ -and (Test-Path -LiteralPath $_) } | Select-Object -First 1
    if (-not $browser) {
        throw "未找到 Microsoft Edge 或 Google Chrome。"
    }

    Start-Process -FilePath $browser -ArgumentList @(
        "--app=$url",
        "--window-size=1600,980",
        "--disable-features=TranslateUI"
    )
} catch {
    Show-StudioError $_.Exception.Message
    exit 1
}
