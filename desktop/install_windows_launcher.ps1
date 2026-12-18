$ErrorActionPreference = "Stop"

$source = Split-Path -Parent $MyInvocation.MyCommand.Path
$desktop = [Environment]::GetFolderPath("Desktop")
$target = Join-Path $desktop "EDA AI Fixer Studio"
New-Item -ItemType Directory -Path $target -Force | Out-Null

foreach ($name in @("studio.ps1", "Studio.cmd", "Studio-Replay.cmd", "Studio-Stop.cmd", "EDA-AI-Fixer.ico")) {
    Copy-Item -LiteralPath (Join-Path $source $name) -Destination (Join-Path $target $name) -Force
}

$powershell = Join-Path $env:SystemRoot "System32\WindowsPowerShell\v1.0\powershell.exe"
$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut((Join-Path $desktop "EDA AI Fixer Studio.lnk"))
$shortcut.TargetPath = $powershell
$shortcut.Arguments = '-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "' + (Join-Path $target "studio.ps1") + '"'
$shortcut.WorkingDirectory = $target
$shortcut.Description = "Launch EDA AI Fixer Studio"

$iconPath = Join-Path $target "EDA-AI-Fixer.ico"
if (Test-Path -LiteralPath $iconPath) {
    $shortcut.IconLocation = "$iconPath,0"
} else {
    $shortcut.IconLocation = "$env:SystemRoot\System32\shell32.dll,220"
}
$shortcut.Save()

$replay = $shell.CreateShortcut((Join-Path $desktop "EDA AI Fixer Studio Replay.lnk"))
$replay.TargetPath = $powershell
$replay.Arguments = $shortcut.Arguments + " -Replay"
$replay.WorkingDirectory = $target
$replay.Description = "Launch EDA AI Fixer Studio with the latest real detection replay"
$replay.IconLocation = $shortcut.IconLocation
$replay.Save()

Write-Output ("Installed desktop replay: " + (Join-Path $desktop "EDA AI Fixer Studio Replay.lnk"))
Write-Output ("Installed desktop launcher: " + (Join-Path $desktop "EDA AI Fixer Studio.lnk"))
