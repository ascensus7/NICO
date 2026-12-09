Option Explicit
Dim shell, fs, root
Set shell = CreateObject("WScript.Shell")
Set fs = CreateObject("Scripting.FileSystemObject")
root = fs.GetParentFolderName(WScript.ScriptFullName)
shell.Run "wscript.exe " & Chr(34) & root & "\launch.vbs" & Chr(34) & " --mode nico --robot-config " & Chr(34) & root & "\configs\robot.hardware.local.json" & Chr(34), 0, False
