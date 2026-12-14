' Double-click launcher for DropSort on Windows (no persistent console window).
Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")

projectDir = fso.GetParentFolderName(WScript.ScriptFullName)
pythonw = projectDir & "\.venv\Scripts\pythonw.exe"
setupBat = projectDir & "\Setup DropSort.bat"

shell.CurrentDirectory = projectDir

If fso.FileExists(pythonw) Then
    shell.Run """" & pythonw & """ -m dropsort", 0, False
Else
    shell.Run """" & setupBat & """", 1, False
End If
