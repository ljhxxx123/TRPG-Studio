Option Explicit

Dim shell, files, root, powershell, command, exitCode
Set shell = CreateObject("WScript.Shell")
Set files = CreateObject("Scripting.FileSystemObject")
root = files.GetParentFolderName(WScript.ScriptFullName)
shell.CurrentDirectory = root
powershell = shell.ExpandEnvironmentStrings("%SystemRoot%") & _
    "\System32\WindowsPowerShell\v1.0\powershell.exe"
command = Quote(powershell) & " -NoProfile -NonInteractive -ExecutionPolicy Bypass -File " & _
    Quote(files.BuildPath(root, "launch_desktop.ps1")) & " -Shortcut"

On Error Resume Next
exitCode = shell.Run(command, 0, True)
If Err.Number <> 0 Then
    MsgBox "TRPG Studio could not launch Windows PowerShell." & vbCrLf & _
        Err.Description, vbExclamation, "TRPG Studio"
    exitCode = 1
End If
WScript.Quit exitCode

Function Quote(value)
    Quote = Chr(34) & value & Chr(34)
End Function
