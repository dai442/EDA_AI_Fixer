$ErrorActionPreference = "Stop"

$source = Split-Path -Parent $MyInvocation.MyCommand.Path
$desktop = [Environment]::GetFolderPath("Desktop")
$target = Join-Path $desktop "EDA AI Fixer Studio"
New-Item -ItemType Directory -Path $target -Force | Out-Null

foreach ($name in @("studio.ps1", "Studio.cmd", "Studio-Replay.cmd", "Studio-Stop.cmd")) {
    Copy-Item -LiteralPath (Join-Path $source $name) -Destination (Join-Path $target $name) -Force
}

$powershell = Join-Path $env:SystemRoot "System32\WindowsPowerShell\v1.0\powershell.exe"
$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut((Join-Path $desktop "EDA AI Fixer Studio.lnk"))
$shortcut.TargetPath = $powershell
$shortcut.Arguments = '-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "' + (Join-Path $target "studio.ps1") + '"'
$shortcut.WorkingDirectory = $target
$shortcut.Description = "Launch EDA AI Fixer Studio"

$programFiles = [Environment]::GetFolderPath("ProgramFiles")
$programFilesX86 = [Environment]::GetFolderPath("ProgramFilesX86")
$edge = @()
if ($programFiles) {
    $edge += Join-Path $programFiles "Microsoft\Edge\Application\msedge.exe"
}
if ($programFilesX86) {
    $edge += Join-Path $programFilesX86 "Microsoft\Edge\Application\msedge.exe"
}
$edgeIcon = $edge | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
if ($edgeIcon) {
    $shortcut.IconLocation = "$edgeIcon,0"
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
