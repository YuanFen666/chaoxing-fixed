param([switch]$Once, [int]$X = 0, [int]$Y = 0)

# 常驻 WPF 菜单：开机就起好，右键只是把窗口 Show 出来，所以没有冷启动等待。
# 触发方式：往 ui\menu.cmd 写一行 "show <x> <y>"，本进程 100ms 轮询一次。
# （WinForms 那套在这台机器上收不到点击，实测四种做法全灭，所以用 WPF。）

# 与 tray_host.ps1 统一用 PMv2：两边 DPI 感知不一致会导致 Cursor.Position 折算坐标错位
Add-Type -Namespace Win32 -Name Dpi -MemberDefinition @'
[DllImport("user32.dll")] public static extern bool SetProcessDpiAwarenessContext(IntPtr ctx);
[DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
'@
$script:dpiMode = 'NONE'
try { if ([Win32.Dpi]::SetProcessDpiAwarenessContext([IntPtr](-4))) { $script:dpiMode = 'PMv2' } } catch {}
if ($script:dpiMode -eq 'NONE') {
    try { if ([Win32.Dpi]::SetProcessDPIAware()) { $script:dpiMode = 'SYSTEM' } } catch {}
}
Add-Type -Namespace 'Win32' -Name 'RectApi' -MemberDefinition @'
[StructLayout(LayoutKind.Sequential)] public struct RECTP { public int L; public int T; public int R; public int B; }
[DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECTP r);
'@

Add-Type -AssemblyName PresentationFramework, PresentationCore, WindowsBase, System.Windows.Forms
Add-Type -Namespace Win32 -Name Fg -MemberDefinition @'
[DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hWnd);
[DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr hWnd, int n);
[DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
[DllImport("user32.dll")] public static extern bool SetWindowPos(IntPtr hWnd, IntPtr after, int x, int y, int cx, int cy, uint flags);
'@


Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
public class MouseHook {
  public delegate IntPtr Proc(int nCode, IntPtr wParam, IntPtr lParam);
  [StructLayout(LayoutKind.Sequential)] public struct POINT { public int X; public int Y; }
  [StructLayout(LayoutKind.Sequential)] public struct MSLLHOOKSTRUCT { public POINT pt; public int mouseData; public int flags; public int time; public IntPtr dwExtraInfo; }
  [DllImport("user32.dll", SetLastError=true)] static extern IntPtr SetWindowsHookEx(int idHook, Proc lpfn, IntPtr hMod, uint dwThreadId);
  [DllImport("user32.dll")] static extern bool UnhookWindowsHookEx(IntPtr hhk);
  [DllImport("user32.dll")] public static extern IntPtr CallNextHookEx(IntPtr hhk, int nCode, IntPtr wParam, IntPtr lParam);
  [DllImport("kernel32.dll", CharSet=CharSet.Auto)] static extern IntPtr GetModuleHandle(string lpModuleName);
  static Proc _proc; static IntPtr _hook = IntPtr.Zero;
  public static bool Install(Proc p) {
    _proc = p;
    _hook = SetWindowsHookEx(14, _proc, GetModuleHandle(null), 0);
    return _hook != IntPtr.Zero;
  }
  public static void Uninstall() { if (_hook != IntPtr.Zero) { UnhookWindowsHookEx(_hook); _hook = IntPtr.Zero; } }
  public static MSLLHOOKSTRUCT Get(IntPtr l) { return (MSLLHOOKSTRUCT)Marshal.PtrToStructure(l, typeof(MSLLHOOKSTRUCT)); }
}
"@

$Root     = Split-Path $PSScriptRoot -Parent
$Log      = Join-Path $PSScriptRoot 'tray.events'
$CmdFile  = Join-Path $PSScriptRoot 'menu.cmd'
$Launcher = Join-Path $Root '配置\启动网课UI.vbs'
$Port     = 7865

function Say([string]$w) {
    try { Add-Content -LiteralPath $Log -Value $w -Encoding UTF8 -ErrorAction SilentlyContinue } catch {}
}

Say ('menu:boot pid=' + $PID + ' dpi=' + $script:dpiMode)

function Do-Open {
    Say 'click:open'
    try {
        $r = Invoke-RestMethod -Uri ('http://127.0.0.1:' + $Port + '/api/haswin') -TimeoutSec 3
        if ($r.exists) {
            $f = Invoke-RestMethod -Uri ('http://127.0.0.1:' + $Port + '/api/focus') -Method Post `
                -ContentType 'application/json' -Body '{}' -TimeoutSec 3
            if ($f.ok) { Say 'click:focused'; return }
            $sh = New-Object -ComObject WScript.Shell
            if ($r.pid -and $sh.AppActivate([int]$r.pid)) { Say 'click:activated'; return }
            if ($sh.AppActivate('网课控制台')) { Say 'click:activated-title'; return }
            Say 'click:focus-failed'
            return
        }
    } catch { Say ('ERR haswin ' + $_.Exception.Message) }
    try { Start-Process -FilePath 'wscript.exe' -ArgumentList ('"' + $Launcher + '"') } catch { Say ('ERR launch ' + $_.Exception.Message) }
}

function Do-Exit {
    Say 'click:exit'
    # 1) 优先走服务端的优雅退出：它自己会停中继、关掉前台 Edge 窗口、写 last_exit.log
    try {
        # 注意：/api/quit 只挂在 GET 路由上，用 POST 会 404 被 catch 吞掉，白等一场
        Invoke-WebRequest -Uri ('http://127.0.0.1:' + $Port + '/api/quit') -Method Get `
            -UseBasicParsing -TimeoutSec 8 | Out-Null
    } catch {}
    Start-Sleep -Seconds 4

    # 2) 服务端没死透就按 pid 补刀
    $pidFile = Join-Path $PSScriptRoot 'server.pid'
    if (Test-Path -LiteralPath $pidFile) {
        $spid = (Get-Content -LiteralPath $pidFile -Raw).Trim()
        if ($spid) { & taskkill /F /T /PID $spid 2>$null | Out-Null }
    }
    # 3) 中继进程
    Get-CimInstance Win32_Process -Filter "Name='node.exe'" |
        Where-Object { $_.CommandLine -like '*ai-failover.mjs*' } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    Get-CimInstance Win32_Process -Filter "Name='wscript.exe'" |
        Where-Object { $_.CommandLine -like '*relay_hidden*' } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    # 4) 前台窗口兜底：只认我们自己的 Edge 配置目录 / 端口，不碰用户自己的浏览器
    Get-CimInstance Win32_Process -Filter "Name='msedge.exe'" |
        Where-Object { $_.CommandLine -match 'ChaoxingUI|127\.0\.0\.1:7865' } |
        ForEach-Object { & taskkill /F /T /PID $_.ProcessId 2>$null | Out-Null }
    # 5) 托盘宿主也要收掉，否则它会 5 秒后把菜单进程再拉起来
    Get-CimInstance Win32_Process -Filter "Name='powershell.exe'" |
        Where-Object { $_.CommandLine -like '*tray_host.ps1*' } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    Say 'exit:done'
    try { [System.Windows.Threading.Dispatcher]::CurrentDispatcher.InvokeShutdown() } catch { exit }
}

function New-Row([string]$text) {
    $border = New-Object System.Windows.Controls.Border
    $border.CornerRadius = '8'
    $border.Background = [System.Windows.Media.Brushes]::Transparent
    $border.Padding = '12,7,12,7'
    $border.Cursor = 'Hand'

    $tb = New-Object System.Windows.Controls.TextBlock
    $tb.Text = $text
    $tb.FontSize = '14'
    $tb.FontFamily = New-Object System.Windows.Media.FontFamily('Microsoft YaHei UI')
    $tb.Foreground = New-Object System.Windows.Media.SolidColorBrush([System.Windows.Media.Color]::FromRgb(28, 28, 32))
    $tb.VerticalAlignment = 'Center'
    $border.Child = $tb

    $script:hover = New-Object System.Windows.Media.SolidColorBrush([System.Windows.Media.Color]::FromRgb(243, 244, 247))
    $border.add_MouseEnter({ param($s, $e) $s.Background = $script:hover })
    $border.add_MouseLeave({ param($s, $e) $s.Background = [System.Windows.Media.Brushes]::Transparent })
    return $border
}

$card = New-Object System.Windows.Controls.Border
$card.CornerRadius = '12'
$card.Background = New-Object System.Windows.Media.SolidColorBrush([System.Windows.Media.Color]::FromRgb(255, 255, 255))
$card.BorderBrush = New-Object System.Windows.Media.SolidColorBrush([System.Windows.Media.Color]::FromRgb(228, 231, 238))
$card.BorderThickness = '1'
$card.Padding = '6'
$card.Width = '196'

$shadow = New-Object System.Windows.Media.Effects.DropShadowEffect
$shadow.BlurRadius = 22
$shadow.ShadowDepth = 5
$shadow.Opacity = 0.20
$shadow.Color = [System.Windows.Media.Colors]::Black
$card.Effect = $shadow

$rowOpen = New-Row '打开控制台'
$rowOpen.add_MouseLeftButtonUp({ param($s, $e) Hide-Menu; Do-Open })
$rowExit = New-Row '退出'
$rowExit.add_MouseLeftButtonUp({ param($s, $e) Hide-Menu; Do-Exit })

$stack = New-Object System.Windows.Controls.StackPanel
[void]$stack.Children.Add($rowOpen)
[void]$stack.Children.Add($rowExit)
$card.Child = $stack

$win = New-Object System.Windows.Window
$win.WindowStyle = 'None'
$win.AllowsTransparency = $true
$win.Background = [System.Windows.Media.Brushes]::Transparent
$win.ShowInTaskbar = $false
$win.Topmost = $true
$win.ResizeMode = 'NoResize'
$win.SizeToContent = 'WidthAndHeight'
$win.WindowStartupLocation = 'Manual'
$win.Visibility = 'Hidden'
$win.Content = $card
$script:win = $win
$script:closed = $false
$script:wasActive = $false
$script:shownAt = [DateTime]::MinValue

function Hide-Menu {
    Say 'menu:hidden'
    try { $script:win.Hide() } catch {}
    $script:visible = $false
    $script:wasActive = $false
}

function Show-MenuAt([int]$x, [int]$y) {
    $w = 208; $h = 96
    # 这台机器上实测 WPF 的 Left/Top 与物理像素 1:1（1536x960 屏），
    # 之前出现的 0.8 倍偏移其实是 SystemParameters.WorkArea 用 DIP 做的钳制，所以改用物理工作区
    $sc = [System.Windows.Forms.Screen]::PrimaryScreen.WorkingArea
    if ($x + $w -gt $sc.Right)  { $x = [int]$sc.Right - $w - 8 }
    if ($y + $h -gt $sc.Bottom) { $y = $y - $h }
    if ($x -lt $sc.Left) { $x = [int]$sc.Left + 8 }
    if ($y -lt $sc.Top)  { $y = [int]$sc.Top + 8 }
    $script:win.Left = $x
    $script:win.Top  = $y
    $script:win.Show()
    # 非 DPI 感知进程会被 Windows 折算坐标（实测 0.8 倍）：读实际矩形反复回正
    try {
        $hp = (New-Object System.Windows.Interop.WindowInteropHelper($script:win)).Handle
        for ($i = 0; $i -lt 4; $i++) {
            $r = New-Object 'Win32.RectApi+RECTP'
            if (-not [Win32.RectApi]::GetWindowRect($hp, [ref]$r)) { break }
            $dx = $x - $r.L; $dy = $y - $r.T
            if ([Math]::Abs($dx) -le 2 -and [Math]::Abs($dy) -le 2) { break }
            $script:win.Left = $script:win.Left + $dx
            $script:win.Top  = $script:win.Top  + $dy
            $script:win.UpdateLayout()
        }
    } catch {}
    $script:win.Activate()
    $helper = New-Object System.Windows.Interop.WindowInteropHelper($script:win)
    [void][Win32.Fg]::SetWindowPos($helper.Handle, [IntPtr](-1), $x, $y, 0, 0, 0x0001 -bor 0x0040)
    [void][Win32.Fg]::SetForegroundWindow($helper.Handle)
    $script:shownAt = [DateTime]::Now
    $script:visible = $true
    Say ('menu:shown vis=' + $script:win.IsVisible + ' at=' + [int]$script:win.Left + ',' + [int]$script:win.Top + ' size=' + [int]$script:win.ActualWidth + 'x' + [int]$script:win.ActualHeight)
}

# 失去焦点就立刻收（和微信一样）。刚显示的头 250ms 不响应，避免 Show 过程中的抖动。
$win.add_Deactivated({
    if ($script:win.IsVisible -and (([DateTime]::Now - $script:shownAt).TotalMilliseconds -gt 250)) {
        Hide-Menu
    }
})
$win.add_Activated({ $script:wasActive = $true })
$win.add_KeyDown({ param($s, $e) if ($e.Key -eq 'Escape') { Hide-Menu } })

if ($Once) {
    Show-MenuAt $X $Y
    $t = New-Object System.Windows.Threading.DispatcherTimer
    $t.Interval = [TimeSpan]::FromSeconds(30)
    $t.add_Tick({ $t.Stop(); Hide-Menu; [System.Windows.Threading.Dispatcher]::CurrentDispatcher.InvokeShutdown() })
    $t.Start()
    [void][System.Windows.Threading.Dispatcher]::Run()
    Say 'wpf:closed'
    exit
}

# 常驻模式：轮询 ui\menu.cmd
$poll = New-Object System.Windows.Threading.DispatcherTimer
$poll.Interval = [TimeSpan]::FromMilliseconds(50)
$poll.add_Tick({
    if (-not (Test-Path -LiteralPath $CmdFile)) { return }
    $line = $null
    try { $line = [System.IO.File]::ReadAllText($CmdFile).TrimStart([char]0xFEFF) } catch { return }
    try { Remove-Item -LiteralPath $CmdFile -Force -ErrorAction SilentlyContinue } catch {}
    if (-not $line) { return }
    $p = $line.Trim().Split(' ')
    if ($p[0] -eq 'show') {
        $mx = if ($p.Count -ge 3) { [int]$p[1] } else { [int]$X }
        $my = if ($p.Count -ge 3) { [int]$p[2] } else { [int]$Y }
        Show-MenuAt $mx $my
    } elseif ($p[0] -eq 'quit') {
        Say 'wpf:quit'
        [System.Windows.Threading.Dispatcher]::CurrentDispatcher.InvokeShutdown()
    }
})
$script:visible = $false
$script:hookProc = [MouseHook+Proc]{
    param([int]$nCode, [IntPtr]$wParam, [IntPtr]$lParam)
    try {
        if ($nCode -ge 0 -and $script:visible) {
            $w = [int]$wParam
            # 0x201 左键按下 / 0x204 右键按下 / 0x202 左键抬起
            if ($w -eq 0x201 -or $w -eq 0x204 -or $w -eq 0x202) {
                if ((([DateTime]::Now - $script:shownAt).TotalMilliseconds) -gt 180) {
                    $info = [MouseHook]::Get($lParam)
                    $inside = $false
                    try {
                        # 本进程 DPI 不感知，Left/Top/ActualWidth 是折算过的虚拟坐标，
                        # 钩子给的 pt 却是物理像素 → 必须用 GetWindowRect 的物理矩形判命中
                        $hp2 = (New-Object System.Windows.Interop.WindowInteropHelper($script:win)).Handle
                        $rr = New-Object 'Win32.RectApi+RECTP'
                        $ok = [Win32.RectApi]::GetWindowRect($hp2, [ref]$rr)
                        if ($ok -and $rr.R -gt $rr.L) {
                            if ($info.pt.X -ge ($rr.L - 4) -and $info.pt.X -le ($rr.R + 4) -and
                                $info.pt.Y -ge ($rr.T - 4) -and $info.pt.Y -le ($rr.B + 4)) { $inside = $true }
                        }
                    } catch {}
                    if ($w -eq 0x201) { Say ('hook:click pt=' + $info.pt.X + ',' + $info.pt.Y + ' inside=' + $inside + ' rect=' + $rr.L + ',' + $rr.T + ',' + $rr.R + ',' + $rr.B + ' ok=' + $ok) }
                    if (-not $inside) { Hide-Menu }
                }
            }
        }
    } catch {}
    return [MouseHook]::CallNextHookEx([IntPtr]::Zero, $nCode, $wParam, $lParam)
}
$hookOk = [MouseHook]::Install($script:hookProc)
Say ('hook:' + $hookOk)

$poll.Start()
try {
    $script:win.Left = -4000; $script:win.Top = -4000
    $script:win.Show(); $script:win.Hide()
} catch {}
Say 'wpf:ready'
[void][System.Windows.Threading.Dispatcher]::Run()
try { [MouseHook]::Uninstall() } catch {}
Say 'wpf:closed'
