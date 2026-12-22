Set fso = CreateObject("Scripting.FileSystemObject")
here = fso.GetParentFolderName(WScript.ScriptFullName)
Set ws = CreateObject("WScript.Shell")
ws.CurrentDirectory = here
Do
  ws.Run "node ai-failover.mjs", 0, True
  WScript.Sleep 3000
Loop
