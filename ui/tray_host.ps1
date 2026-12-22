param([int]$Port = 7865, [switch]$TestPopup)

Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
[System.Windows.Forms.Application]::EnableVisualStyles()

# 声明 DPI 感知（PMv2），避免 125% 缩放下托盘图标/菜单被位图拉伸发虚
Add-Type -Namespace Win32 -Name DpiAware -MemberDefinition @'
[DllImport("user32.dll")] public static extern bool SetProcessDpiAwarenessContext(IntPtr ctx);
[DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
'@
$script:dpiMode = 'NONE'
try {
    if ([Win32.DpiAware]::SetProcessDpiAwarenessContext([IntPtr](-4))) { $script:dpiMode = 'PMv2' }
} catch {}
if ($script:dpiMode -eq 'NONE') {
    try { if ([Win32.DpiAware]::SetProcessDPIAware()) { $script:dpiMode = 'SYSTEM' } } catch {}
}

Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public class TrayWin {
  [DllImport("user32.dll", CharSet=CharSet.Unicode)]
  public static extern IntPtr FindWindow(string cls, string win);
  [DllImport("kernel32.dll")] public static extern IntPtr GetConsoleWindow();
  [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr h, int cmd);
  [DllImport("user32.dll")] public static extern int GetWindowLong(IntPtr h, int idx);
  [DllImport("user32.dll")] public static extern int SetWindowLong(IntPtr h, int idx, int val);
  [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
}
'@

$ch = [TrayWin]::GetConsoleWindow()
if ($ch -ne [IntPtr]::Zero) {
    $ex = [TrayWin]::GetWindowLong($ch, -20)
    [void][TrayWin]::SetWindowLong($ch, -20, $ex -bor 0x80)
    [void][TrayWin]::ShowWindow($ch, 0)
}

$Icon     = 'C:\Users\Public\chaoxingui-icon.ico'
$Tip      = '网课控制台'
$Log      = Join-Path $PSScriptRoot 'tray.events'
$WinTitle = '网课控制台'
$Launcher = Join-Path (Split-Path $PSScriptRoot -Parent) '配置\启动网课UI.vbs'

function Say([string]$w) {
    try { Add-Content -LiteralPath $Log -Value $w -Encoding UTF8 -ErrorAction SilentlyContinue } catch {}
}

Say 'boot'

function Show-Console {
    Say 'click:open'
    try {
        $r = Invoke-RestMethod -Uri ('http://127.0.0.1:' + $Port + '/api/haswin') -TimeoutSec 3
        if ($r.exists) {
            $f = Invoke-RestMethod -Uri ('http://127.0.0.1:' + $Port + '/api/focus') -Method Post `
                -ContentType 'application/json' -Body '{}' -TimeoutSec 3
            if ($f.ok) { Say 'click:focused'; return }
            $sh = New-Object -ComObject WScript.Shell
            if ($r.pid -and $sh.AppActivate([int]$r.pid)) { Say 'click:activated'; return }
            if ($sh.AppActivate($WinTitle)) { Say 'click:activated-title'; return }
            Say 'click:focus-failed'
            return
        }
    } catch { Say ('ERR haswin ' + $_.Exception.Message) }
    try { Start-Process -FilePath 'wscript.exe' -ArgumentList ('"' + $Launcher + '"') } catch { Say ('ERR launch ' + $_.Exception.Message) }
}

function Do-Quit {
    Say 'click:exit'
    try {
        Invoke-RestMethod -Uri ('http://127.0.0.1:' + $Port + '/api/relay') -Method Post `
            -ContentType 'application/json' -Body '{"action":"exit"}' -TimeoutSec 5 | Out-Null
    } catch {}
    Start-Sleep -Seconds 3
    $pidFile = Join-Path $PSScriptRoot 'server.pid'
    if (Test-Path $pidFile) {
        $spid = (Get-Content $pidFile -Raw).Trim()
        if ($spid) { & taskkill /F /PID $spid 2>$null | Out-Null }
    }
    Get-CimInstance Win32_Process -Filter "Name='node.exe'" |
        Where-Object { $_.CommandLine -like '*ai-failover.mjs*' } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    Get-CimInstance Win32_Process -Filter "Name='wscript.exe'" |
        Where-Object { $_.CommandLine -like '*relay_hidden*' } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    exit
}

$script:popup = $null

function New-RoundPath([int]$w, [int]$h, [int]$r) {
    $p = New-Object System.Drawing.Drawing2D.GraphicsPath
    $d = 2 * $r
    $p.AddArc(0, 0, $d, $d, 180, 90)
    $p.AddArc($w - $d, 0, $d, $d, 270, 90)
    $p.AddArc($w - $d, $h - $d, $d, $d, 0, 90)
    $p.AddArc(0, $h - $d, $d, $d, 90, 90)
    $p.CloseFigure()
    return $p
}

function New-ItemLabel([int]$top, [string]$text) {
    # 只负责画和悬停；点击事件由调用方挂（不能在这里传 scriptblock，作用域会丢）
    $l = New-Object System.Windows.Forms.Label
    $l.Text = $text
    $l.AutoSize = $false
    $l.TextAlign = 'MiddleLeft'
    $l.Location = New-Object System.Drawing.Point(0, $top)
    $l.Size = New-Object System.Drawing.Size(176, 40)
    $l.Padding = New-Object System.Windows.Forms.Padding(16, 0, 0, 0)
    $l.Font = New-Object System.Drawing.Font('Microsoft YaHei UI', 10)
    $l.ForeColor = [System.Drawing.Color]::FromArgb(28, 28, 32)
    $l.BackColor = [System.Drawing.Color]::White
    $l.Cursor = 'Hand'
    $l.add_MouseEnter({ $this.BackColor = [System.Drawing.Color]::FromArgb(243, 244, 247) })
    $l.add_MouseLeave({ $this.BackColor = [System.Drawing.Color]::White })
    return $l
}

function Show-Popup([int]$x, [int]$y) {
    if ($script:popup -ne $null -and -not $script:popup.IsDisposed) {
        $script:popup.Close()
        $script:popup.Dispose()
        $script:popup = $null
        return
    }
    $w = 176; $h = 92
    $f = New-Object System.Windows.Forms.Form
    $f.FormBorderStyle = 'None'
    $f.ShowInTaskbar = $false
    $f.TopMost = $true
    $f.StartPosition = 'Manual'
    $f.BackColor = [System.Drawing.Color]::White
    $f.Size = New-Object System.Drawing.Size($w, $h)
    $f.Region = New-Object System.Drawing.Region (New-RoundPath $w $h 12)

    $l1 = New-ItemLabel 4 '打开控制台'
    $l2 = New-ItemLabel 44 '退出'
    $f.add_MouseUp({
        try {
            $pt = $f.PointToClient([System.Windows.Forms.Cursor]::Position)
            Say ('form:click y=' + $pt.Y)
            $script:popup.Close()
            if ($pt.Y -lt 44) { Show-Console } else { Do-Quit }
        } catch { Say ('ERR ' + $_.Exception.Message) }
    })
    $f.Controls.Add($l1)
    $f.Controls.Add($l2)

    $scr = [System.Windows.Forms.Screen]::FromPoint((New-Object System.Drawing.Point($x, $y))).WorkingArea
    if ($x + $w -gt $scr.Right) { $x = $scr.Right - $w - 8 }
    if ($y + $h -gt $scr.Bottom) { $y = $y - $h }
    if ($x -lt $scr.Left) { $x = $scr.Left + 8 }
    if ($y -lt $scr.Top) { $y = $scr.Top + 8 }
    $f.Location = New-Object System.Drawing.Point($x, $y)

    $f.add_Deactivate({ if ($script:popup -ne $null) { $script:popup.Close() } })
    $f.add_KeyDown({ if ($_.KeyCode -eq 'Escape') { $script:popup.Close() } })

    $script:popup = $f
    $f.Show()
    $f.Activate()
    [void][TrayWin]::SetForegroundWindow($f.Handle)
}

if ($TestPopup) {
    Show-Popup 900 300
    while ($true) { [System.Windows.Forms.Application]::DoEvents(); Start-Sleep -Milliseconds 100 }
    exit
}

$script:mtx = New-Object System.Threading.Mutex($false, 'ChaoxingTrayHostMutex')
if (-not $script:mtx.WaitOne(0)) { Say 'dupe'; exit 0 }

$ico = $null
if (Test-Path -LiteralPath $Icon) {
    try { $ico = New-Object System.Drawing.Icon($Icon, 32, 32) } catch { $ico = $null }
}
if ($ico -eq $null) { $ico = [System.Drawing.SystemIcons]::Application }

$ni = New-Object System.Windows.Forms.NotifyIcon
$ni.Icon = $ico
$ni.Text = $Tip

# 常驻 WPF 菜单进程：托盘起来时就先拉起，右键只是给它写一行命令，所以立刻出菜单
$script:menuPs   = Join-Path $PSScriptRoot 'menu_wpf.ps1'
$script:menuCmd  = Join-Path $PSScriptRoot 'menu.cmd'

function Start-MenuHelper {
    $alive = $false
    try {
        $alive = @(Get-CimInstance Win32_Process -Filter "Name='powershell.exe'" |
            Where-Object { $_.CommandLine -like '*menu_wpf.ps1*' }).Count -gt 0
    } catch {}
    if ($alive) { Say 'menu:already'; return }
    try {
        Start-Process -FilePath 'powershell.exe' -WindowStyle Hidden -ArgumentList @(
            '-NoProfile','-STA','-ExecutionPolicy','Bypass','-File', $script:menuPs
        ) | Out-Null
        Say 'menu:spawn'
    } catch { Say ('ERR menu ' + $_.Exception.Message) }
}

$ni.add_MouseUp({
    if ($_.Button -eq [System.Windows.Forms.MouseButtons]::Right) {
        $p = [System.Windows.Forms.Cursor]::Position
        try {
            [System.IO.File]::WriteAllText($script:menuCmd, ('show {0} {1}' -f $p.X, ($p.Y - 96)))
        } catch { Say ('ERR menucmd ' + $_.Exception.Message) }
    } elseif ($_.Button -eq [System.Windows.Forms.MouseButtons]::Left) {
        Say 'click:open'
        Show-Console
    }
})
$ni.Visible = $true
Start-MenuHelper
$script:trayHwnd = [TrayWin]::FindWindow('Shell_TrayWnd', $null)
Say ('ready icon=' + $ico.Width + 'x' + $ico.Height + ' dpi=' + $script:dpiMode)

$script:last = [DateTime]::Now
$script:miss = 0
while ($true) {
    [System.Windows.Forms.Application]::DoEvents()
    Start-Sleep -Milliseconds 100
    if (([DateTime]::Now - $script:last).TotalSeconds -gt 5) {
        $script:last = [DateTime]::Now
        # 菜单进程掉了就补起来（否则右键写菜单文件没人接）
        try {
            $mn = @(Get-CimInstance Win32_Process -Filter "Name='powershell.exe'" |
                Where-Object { $_.CommandLine -like '*menu_wpf.ps1*' }).Count
            if ($mn -eq 0) { Start-MenuHelper }
        } catch {}
        $alive = $false
        try {
            $c = New-Object System.Net.Sockets.TcpClient
            $iar = $c.BeginConnect('127.0.0.1', $Port, $null, $null)
            if ($iar.AsyncWaitHandle.WaitOne(600)) { $c.EndConnect($iar); $alive = $true }
            $c.Close()
        } catch {}
        if ($alive) { $script:miss = 0 } else { $script:miss = $script:miss + 1 }
        if ($script:miss -ge 3) { break }
        $h2 = [TrayWin]::FindWindow('Shell_TrayWnd', $null)
        if ($h2 -ne $script:trayHwnd) {
            $script:trayHwnd = $h2
            Start-Sleep -Milliseconds 900
            $ni.Visible = $true
            Say 'readd'
        }
    }
}
try { [System.IO.File]::WriteAllText($script:menuCmd, 'quit') } catch {}
$ni.Visible = $false
$ni.Dispose()
