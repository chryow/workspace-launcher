<#
.SYNOPSIS
    Creates a one-click Windows Desktop shortcut for a Workspace Launcher profile.
.EXAMPLE
    .\scripts\create_shortcut.ps1 -Profile gaming
.EXAMPLE
    .\scripts\create_shortcut.ps1 -Profile gaming -ShortcutName "Snap Gaming Layout" -SnapOnly
#>
param(
    [Parameter(Mandatory = $true)]
    [string]$Profile,

    [string]$ShortcutName = "",

    [switch]$SnapOnly
)

$ErrorActionPreference = "Stop"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$RepoDir = Split-Path -Parent $ScriptDir
$VbsPath = Join-Path $ScriptDir "run_silent.vbs"

if (-not (Test-Path $VbsPath)) {
    throw "Could not find silent launcher at $VbsPath"
}

if ([string]::IsNullOrWhiteSpace($ShortcutName)) {
    $TitleCase = (Get-Culture).TextInfo.ToTitleCase($Profile)
    if ($SnapOnly) {
        $ShortcutName = "Snap $TitleCase Workspace"
    } else {
        $ShortcutName = "Launch $TitleCase Workspace"
    }
}

$DesktopPath = [Environment]::GetFolderPath("Desktop")
$ShortcutPath = Join-Path $DesktopPath "$ShortcutName.lnk"

$ArgsList = "`"$VbsPath`" `"$Profile`""
if ($SnapOnly) {
    $ArgsList += " --snap-only"
}

$WshShell = New-Object -ComObject WScript.Shell
$Shortcut = $WshShell.CreateShortcut($ShortcutPath)
$Shortcut.TargetPath = "wscript.exe"
$Shortcut.Arguments = $ArgsList
$Shortcut.WorkingDirectory = $RepoDir
$Shortcut.Description = "One-Click Workspace Launcher ($Profile)"
$Shortcut.IconLocation = "shell32.dll,24"
$Shortcut.Save()

Write-Host "Created Desktop shortcut: $ShortcutPath" -ForegroundColor Green
