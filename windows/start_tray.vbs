Set fso = CreateObject("Scripting.FileSystemObject")
scriptDir = fso.GetParentFolderName(WScript.ScriptFullName)
rootDir = fso.GetParentFolderName(scriptDir)
Set shell = CreateObject("WScript.Shell")
shell.CurrentDirectory = rootDir
shell.Run "uv run juicer tray", 0, False
