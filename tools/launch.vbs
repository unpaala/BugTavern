' BugTavern launcher. ASCII only: Windows Script Host reads .vbs as ANSI,
' so UTF-8 Chinese comments in this file can break parsing (2026-12-08).
' Usage: wscript.exe "D:\Demo\BugTavern\tools\launch.vbs"
'
' 2026-12-08: do NOT launch the console Python directly from WScript.Shell.Run.
' wscript has no valid stdout/stderr handles, so the process exits silently.
' Use launch_ui.cmd to redirect output to temp\ui.log; Run(...,0) hides only
' the cmd window, the WebView2 window still shows (verified).
Option Explicit
Dim fso, sh, root, launcher
Set fso = CreateObject("Scripting.FileSystemObject")
Set sh = CreateObject("WScript.Shell")
root = fso.GetParentFolderName(fso.GetParentFolderName(WScript.ScriptFullName))

launcher = root & "\tools\launch_ui.cmd"
If Not fso.FileExists(launcher) Then
    MsgBox "Missing tools\launch_ui.cmd. Check install dir: " & root, 16, "BugTavern"
    WScript.Quit 1
End If

sh.CurrentDirectory = root
' Run(...,0) hides the cmd console; WebView2 main window is created normally.
sh.Run """" & launcher & """", 0, False
