' Launch the Chaoxing UI console (ASCII-only source; cscript reads .vbs as ANSI/GBK).
'   1) start the local server on 127.0.0.1:7865 if it is not listening,
'   2) open it in an Edge app window.
' Paths are derived from this script's own location (<root>\config\this.vbs),
' so no non-ASCII literal is needed here at all.
' Failure path never shows a MsgBox (a modal box would hang the caller): it logs.

Option Explicit

Dim fso, ws, here, root, py, srv, logf, port, url, edge
Set fso = CreateObject("Scripting.FileSystemObject")
Set ws  = CreateObject("WScript.Shell")

here = fso.GetParentFolderName(WScript.ScriptFullName)     ' <root>\config  (or ui)
root = fso.GetParentFolderName(here)                        ' <root>
If Not fso.FolderExists(root & "\ui") Then root = here      ' launched from elsewhere
py   = root & "\.build-py313\python.exe"
srv  = root & "\ui\server.py"
logf = root & "\ui\launcher.log"
port = 7865
url  = "http://127.0.0.1:" & port & "/"

Sub Say(msg)
  Dim f
  On Error Resume Next
  Set f = fso.OpenTextFile(logf, 8, True)
  If Err.Number = 0 Then
    f.WriteLine Now & "  " & msg
    f.Close
  End If
  Err.Clear
  On Error GoTo 0
End Sub

Function HasWindow()
  ' 问服务端“现在有没有控制台窗口”，有就别再开一个
  Dim req, ok, body
  HasWindow = False
  ok = False
  On Error Resume Next
  Set req = CreateObject("MSXML2.ServerXMLHTTP.6.0")
  If Err.Number <> 0 Then
    Err.Clear
    Set req = CreateObject("Microsoft.XMLHTTP")
  End If
  If Err.Number = 0 Then ok = True
  Err.Clear
  If ok Then
    req.Open "GET", "http://127.0.0.1:" & port & "/api/haswin", False
    req.Send
    If Err.Number = 0 Then
      If req.Status = 200 Then
        body = Replace(req.ResponseText, " ", "")
        ' 注意：不能只找 "true"，返回里 {"ok": true, "exists": false} 也含 true，会把判断搞反
        If InStr(body, """exists"":true") > 0 Then HasWindow = True
      End If
    End If
  End If
  Err.Clear
  On Error GoTo 0
End Function

Function Listening()
  ' 用 HTTP 探活，不要用 ws.Exec 跑 netstat——Exec 会弹一串 cmd 黑窗
  Dim req, ok
  Listening = False
  ok = False
  On Error Resume Next
  Set req = CreateObject("MSXML2.ServerXMLHTTP.6.0")
  If Err.Number <> 0 Then
    Err.Clear
    Set req = CreateObject("Microsoft.XMLHTTP")
  End If
  If Err.Number = 0 Then ok = True
  Err.Clear
  If ok Then
    req.Open "GET", "http://127.0.0.1:" & port & "/api/state", False
    req.Send
    If Err.Number = 0 Then
      If req.Status = 200 Then Listening = True
    End If
  End If
  Err.Clear
  On Error GoTo 0
End Function

Function FocusWindow()
  ' 让服务端按精确窗口句柄恢复并置前，避免 AppActivate 的模糊标题匹配
  Dim req, ok, body
  FocusWindow = False
  ok = False
  On Error Resume Next
  Set req = CreateObject("MSXML2.ServerXMLHTTP.6.0")
  If Err.Number <> 0 Then
    Err.Clear
    Set req = CreateObject("Microsoft.XMLHTTP")
  End If
  If Err.Number = 0 Then ok = True
  Err.Clear
  If ok Then
    req.Open "POST", "http://127.0.0.1:" & port & "/api/focus", False
    req.setRequestHeader "Content-Type", "application/json"
    req.Send "{}"
    If Err.Number = 0 Then
      If req.Status = 200 Then
        body = Replace(req.ResponseText, " ", "")
        If InStr(body, """ok"":true") > 0 Then FocusWindow = True
      End If
    End If
  End If
  Err.Clear
  On Error GoTo 0
End Function

Say "--- launch requested"

If Not fso.FileExists(py) Then Say "ERROR python missing: " & py : WScript.Quit 1
If Not fso.FileExists(srv) Then Say "ERROR server.py missing: " & srv : WScript.Quit 1

If Not Listening() Then
  Dim cmd, rc, pid, wmi, proc, i
  cmd = """" & py & """ """ & srv & """ --port " & port
  Say "starting: " & cmd

  rc = 1
  On Error Resume Next
  Set wmi  = GetObject("winmgmts:{impersonationLevel=impersonate}!\\.\root\cimv2")
  Set proc = wmi.Get("Win32_Process")
  rc = proc.Create(cmd, root, Null, pid)
  Err.Clear
  On Error GoTo 0
  Say "WMI Create rc=" & rc & " pid=" & pid

  If rc <> 0 Then
    ws.Run "cmd /c start ""chaoxing-ui"" /min """ & py & """ """ & srv & """ --port " & port, 0, False
    Say "fallback used: cmd start"
  End If

  For i = 1 To 24
    WScript.Sleep 500
    If Listening() Then Exit For
  Next
End If

If Not Listening() Then
  Say "ERROR server not listening on " & port
  WScript.Quit 1
End If

Say "server up on " & port & " -> opening window"

' 托盘由启动器拉起：只有 wscript 起的 PowerShell，任务栏才会显示我们的图标（实测）
Dim psh, trayHost
psh = "C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe"
trayHost = fso.BuildPath(root, "ui\tray_host.ps1")
Dim trayLaunch
trayLaunch = fso.BuildPath(root, "ui\tray_launch.vbs")
If fso.FileExists(trayLaunch) And fso.FileExists(psh) Then
  ' 用 wscript 启动托盘：Run 的窗口样式 0 → 连黑窗闪一下都不会有，图标照样能进托盘
  ws.Run "wscript.exe """ & trayLaunch & """", 0, False
  Say "tray launched (hidden vbs)"
Else
  Say "tray launcher missing: " & trayLaunch
End If


edge = "C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
If Not fso.FileExists(edge) Then edge = "C:\Program Files\Microsoft\Edge\Application\msedge.exe"
Dim focused
Dim winTitle
winTitle = ChrW(32593) & ChrW(35838) & ChrW(25511) & ChrW(21046) & ChrW(21488)
focused = HasWindow()
If focused Then
  If FocusWindow() Then
    Say "window already open -> focused"
  Else
    On Error Resume Next
    ws.AppActivate winTitle
    Err.Clear
    On Error GoTo 0
    Say "window already open -> activated"
  End If
End If
If Not focused Then
  If fso.FileExists(edge) Then
    Dim prof
    prof = ws.ExpandEnvironmentStrings("%LOCALAPPDATA%") & "\ChaoxingUI"
    ws.Run """" & edge & """ --app=" & url & " --user-data-dir=""" & prof & """ --window-size=1320,1140 --force-dark-mode", 1, False
    Say "opened edge app window"
  Else
    ws.Run url, 1, False
    Say "opened default browser"
  End If
End If
