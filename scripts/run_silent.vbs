' Silent Windows wrapper to run One-Click Workspace Launcher without a console flash.
' Usage: wscript.exe run_silent.vbs <profile_name> [--snap-only] [--sequential]

Option Explicit

Dim fso, shell, scriptDir, repoDir, launcherPath, profileName, extraArgs, i, arg, pyArgs, re
Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")

scriptDir = fso.GetParentFolderName(WScript.ScriptFullName)
repoDir = fso.GetParentFolderName(scriptDir)
launcherPath = repoDir & "\launcher.py"

If WScript.Arguments.Count < 1 Then
    MsgBox "Usage: wscript.exe run_silent.vbs <profile_name> [--snap-only]", vbExclamation, "Workspace Launcher"
    WScript.Quit 1
End If

profileName = Trim(WScript.Arguments(0))

' Strictly validate profile name to prevent command-line / quote injection or path traversal
Set re = New RegExp
re.Pattern = "^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$"
re.IgnoreCase = False
If (Not re.Test(profileName)) Or (InStr(profileName, "..") > 0) Then
    MsgBox "Invalid profile name: " & profileName, vbCritical, "Workspace Launcher"
    WScript.Quit 1
End If

' Strictly allowlist optional CLI flags
extraArgs = ""
For i = 1 To WScript.Arguments.Count - 1
    arg = Trim(WScript.Arguments(i))
    If arg = "--snap-only" Or arg = "--sequential" Then
        extraArgs = extraArgs & " " & arg
    Else
        MsgBox "Unsupported argument: " & arg, vbCritical, "Workspace Launcher"
        WScript.Quit 1
    End If
Next

pyArgs = """" & launcherPath & """ launch " & profileName & extraArgs
shell.CurrentDirectory = repoDir

' Try pythonw.exe -B first (no __pycache__ disk writes), then fall back to pyw.exe -B
On Error Resume Next
shell.Run "pythonw.exe -B " & pyArgs, 0, False
If Err.Number <> 0 Then
    Err.Clear
    shell.Run "pyw.exe -B " & pyArgs, 0, False
    If Err.Number <> 0 Then
        MsgBox "Could not find pythonw.exe or pyw.exe. Make sure Python 3.10+ is installed.", vbCritical, "Workspace Launcher"
        WScript.Quit 1
    End If
End If
On Error GoTo 0
