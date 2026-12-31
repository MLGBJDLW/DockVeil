Set fso = CreateObject("Scripting.FileSystemObject")
Set sh = CreateObject("WScript.Shell")
dir = fso.GetParentFolderName(WScript.ScriptFullName)
exe = dir & "\DockVeil.exe"
If fso.FileExists(exe) Then
    sh.Run """" & exe & """", 0, False
Else
    pyw = dir & "\.venv\Scripts\pythonw.exe"
    script = dir & "\main.py"
    sh.Run """" & pyw & """ """ & script & """", 0, False
End If
