Option Explicit
Dim shell, fs, root, paths, py, item, command, arg
Set shell = CreateObject("WScript.Shell")
Set fs = CreateObject("Scripting.FileSystemObject")
root = fs.GetParentFolderName(WScript.ScriptFullName)
paths = Array(root & "\.runtime\python\python.exe", root & "\.venv\Scripts\python.exe", shell.ExpandEnvironmentStrings("%VIRTUAL_ENV%") & "\Scripts\python.exe", shell.ExpandEnvironmentStrings("%USERPROFILE%") & "\Envs\thriss311\Scripts\python.exe")
py = "python.exe"
For Each item In paths
    If fs.FileExists(item) Then
        py = item
        Exit For
    End If
Next
shell.CurrentDirectory = root
shell.Environment("PROCESS")("PYTHONPATH") = root & "\src"
shell.Environment("PROCESS")("PYTHONDONTWRITEBYTECODE") = "1"
command = Chr(34) & py & Chr(34) & " -B " & Chr(34) & root & "\tools\desktop_launch.py" & Chr(34)
For Each arg In WScript.Arguments
    command = command & " " & Chr(34) & Replace(arg, Chr(34), "") & Chr(34)
Next
shell.Run command, 0, False
