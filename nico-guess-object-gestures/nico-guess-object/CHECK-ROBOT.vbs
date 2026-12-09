Option Explicit
Dim shell, fs, root, py
Set shell = CreateObject("WScript.Shell")
Set fs = CreateObject("Scripting.FileSystemObject")
root = fs.GetParentFolderName(WScript.ScriptFullName)
shell.CurrentDirectory = root
shell.Environment("PROCESS")("PYTHONDONTWRITEBYTECODE") = "1"
py = root & "\.runtime\python\python.exe"
If Not fs.FileExists(py) Then py = root & "\.venv\Scripts\python.exe"
shell.Run Chr(34) & py & Chr(34) & " -B " & Chr(34) & root & "\tools\robot_hardware_check.py" & Chr(34) & " --show", 0, False
