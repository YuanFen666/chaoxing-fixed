Set fso = CreateObject("Scripting.FileSystemObject")
here = fso.GetParentFolderName(WScript.ScriptFullName)
Set ws = CreateObject("WScript.Shell")
ps = "C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe"
host = here & "\tray_host.ps1"
ws.Run """" & ps & """ -NoProfile -ExecutionPolicy Bypass -File """ & host & """", 0, False
