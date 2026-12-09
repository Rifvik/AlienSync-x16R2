Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")
dir = fso.GetParentFolderName(WScript.ScriptFullName)
script = dir & "\aliensync.py"

' Prefer Python 3.11 Store pythonw.exe if present, else PATH pythonw.exe
pyw = shell.ExpandEnvironmentStrings("%LOCALAPPDATA%\Microsoft\WindowsApps\pythonw.exe")
If Not fso.FileExists(pyw) Then
    pyw = "pythonw.exe"
End If

shell.CurrentDirectory = dir
shell.Run """" & pyw & """ """ & script & """", 0, False
