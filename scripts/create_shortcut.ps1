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
    [ValidatePattern('^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$')]
    [string]$Profile,

    [string]$ShortcutName = "",

    [switch]$SnapOnly
)

$ErrorActionPreference = "Stop"

if ($Profile.Contains("..")) {
    throw "Invalid profile name: '..' is not allowed."
}

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$RepoDir = Split-Path -Parent $ScriptDir
$VbsPath = Join-Path $ScriptDir "run_silent.vbs"

if (-not (Test-Path -LiteralPath $VbsPath)) {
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

# Reject path traversal, path separators, quotes, and invalid Windows filename chars
if ($ShortcutName.Contains("..") -or $ShortcutName -match '[\\/:*?"<>|\r\n\0]') {
    throw "Invalid shortcut name '$ShortcutName'."
}

$DesktopPath = [System.IO.Path]::GetFullPath([Environment]::GetFolderPath("Desktop"))
$ShortcutPath = [System.IO.Path]::GetFullPath((Join-Path $DesktopPath "$ShortcutName.lnk"))
if (-not $ShortcutPath.StartsWith($DesktopPath + [System.IO.Path]::DirectorySeparatorChar, [System.StringComparison]::OrdinalIgnoreCase)) {
    throw "Refusing to create shortcut outside Desktop directory."
}

$WscriptPath = Join-Path $env:SystemRoot "System32\wscript.exe"
if (-not (Test-Path -LiteralPath $WscriptPath)) {
    throw "Could not locate System32 wscript.exe at $WscriptPath"
}

$ArgsList = "`"$VbsPath`" $Profile"
if ($SnapOnly) {
    $ArgsList += " --snap-only"
}

$WshShell = New-Object -ComObject WScript.Shell
$Shortcut = $WshShell.CreateShortcut($ShortcutPath)
$Shortcut.TargetPath = $WscriptPath
$Shortcut.Arguments = $ArgsList
$Shortcut.WorkingDirectory = $RepoDir
$Shortcut.Description = "One-Click Workspace Launcher ($Profile)"
$Shortcut.IconLocation = (Join-Path $env:SystemRoot "System32\shell32.dll") + ",24"
$Shortcut.Save()

Write-Host "Created Desktop shortcut: $ShortcutPath" -ForegroundColor Green
