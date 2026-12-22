# -*- coding: utf-8 -*-
"""托盘：常驻 PowerShell 跑 NotifyIcon。

踩过的坑（别重走）：
1. 图标只认 C:\\Users\\Public 下纯 ASCII 路径的 .ico（中文路径、E: 盘都不显示）；
2. **谁拉起托盘进程决定了图标能不能显示**：由 python 直接 Popen / cmd start 起的 PS，
   NotifyIcon 建成功了但任务栏里没有；由 wscript（用户双击启动器）或 WMI 起来的才有。
   所以正式流程是「启动器 VBS 负责拉起托盘」，python 这边只负责准备脚本 + 读事件文件；
   只有在没有启动器（比如命令行手工起服务）时才退化成自己拉起。
3. 事件不能走 stdout（VBS 拉起的进程拿不到管道），统一写 tray.events 文件，python 轮询。
4. 资源管理器重启会清空托盘，PS 里用 FindWindow('Shell_TrayWnd') 变化来补回图标。
"""
from __future__ import annotations

import os
import shutil
import subprocess
import threading
from pathlib import Path
import time

HERE = os.path.dirname(os.path.abspath(__file__))
HOST = os.path.join(HERE, "tray_host.ps1")
EVENTS = os.path.join(HERE, "tray.events")
ASCII_ICON_FILE = r"C:\Users\Public\chaoxingui-icon.ico"

PS_TEMPLATE = r"""
param([int]$Port = __PORT__)
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
[System.Windows.Forms.Application]::EnableVisualStyles()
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
}
'@
# 藏掉自己的控制台窗口，并去掉它的任务栏按钮（WS_EX_TOOLWINDOW）
$ch = [TrayWin]::GetConsoleWindow()
if ($ch -ne [IntPtr]::Zero) {
    $ex = [TrayWin]::GetWindowLong($ch, -20)
    [void][TrayWin]::SetWindowLong($ch, -20, $ex -bor 0x80)
    [void][TrayWin]::ShowWindow($ch, 0)
}

$Icon = '__ICON__'
$Tip  = '__TIP__'
$Log  = '__LOG__'
$WinTitle = '__WINTITLE__'
$Launcher = '__LAUNCHER__'

function Show-Console {
    # 有窗口就切到前台，没有就让启动器开一个（托盘进程有界面权限，这条路稳）
    try {
        $sh = New-Object -ComObject WScript.Shell
        if ($sh.AppActivate($WinTitle)) { return }
    } catch {}
    try { Start-Process -FilePath 'wscript.exe' -ArgumentList ('"' + $Launcher + '"') } catch {}
    Say 'open'
}

function Say([string]$w) {
    try { Add-Content -LiteralPath $Log -Value $w -Encoding UTF8 -ErrorAction SilentlyContinue } catch {}
}

$script:mtx = New-Object System.Threading.Mutex($false, 'ChaoxingTrayHostMutex')
if (-not $script:mtx.WaitOne(0)) { Say 'dupe'; exit 0 }

$ico = $null
if (Test-Path -LiteralPath $Icon) {
    try { $ico = New-Object System.Drawing.Icon($Icon, 32, 32) } catch { $ico = $null }
}
if ($ico -eq $null) { $ico = [System.Drawing.SystemIcons]::Application }

$script:ni = $null
$script:menu = $null

function New-TrayIcon {
    if ($script:ni -ne $null) { try { $script:ni.Visible = $false; $script:ni.Dispose() } catch {} }
    $n = New-Object System.Windows.Forms.NotifyIcon
    $n.Icon = $ico
    $n.Text = $Tip
    $n.ContextMenuStrip = $script:menu
    $n.add_MouseClick({ Show-Console })
    $n.add_MouseDoubleClick({ Show-Console })
    $n.Visible = $true
    $script:ni = $n
}

$menu = New-Object System.Windows.Forms.ContextMenuStrip
$mOpen = New-Object System.Windows.Forms.ToolStripMenuItem
$mOpen.Text = [string]::Concat([char]0x6253, [char]0x5F00, [char]0x63A7, [char]0x5236, [char]0x53F0)
$mOpen.Add_Click({ Show-Console })
$mExit = New-Object System.Windows.Forms.ToolStripMenuItem
$mExit.Text = [string]::Concat([char]0x9000, [char]0x51FA)
$mExit.Add_Click({
    Say 'exit'
    # 先走 HTTP 让服务端自己收工（不依赖它的事件线程是否还活着）
    try {
        $body = '{"action":"exit"}'
        Invoke-RestMethod -Uri ('http://127.0.0.1:' + $Port + '/api/relay') -Method Post `
            -ContentType 'application/json' -Body $body -TimeoutSec 5 | Out-Null
    } catch {}
    Start-Sleep -Seconds 3
    $alive = $false
    try {
        $c = New-Object System.Net.Sockets.TcpClient
        $iar = $c.BeginConnect('127.0.0.1', $Port, $null, $null)
        if ($iar.AsyncWaitHandle.WaitOne(500)) { $c.EndConnect($iar); $alive = $true }
        $c.Close()
    } catch {}
    if ($alive) {
        # 服务端没响应退出事件，直接按 pid 干掉，再收掉中继
        $pidFile = Join-Path (Split-Path $Log -Parent) 'server.pid'
        if (Test-Path $pidFile) {
            $spid = (Get-Content $pidFile -Raw).Trim()
            if ($spid) { & taskkill /F /PID $spid 2>$null | Out-Null }
        }
        & taskkill /F /IM node.exe /FI 'WINDOWTITLE eq ai-failover*' 2>$null | Out-Null
        Get-CimInstance Win32_Process -Filter "Name='node.exe'" |
            Where-Object { $_.CommandLine -like '*ai-failover.mjs*' } |
            ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
        Get-CimInstance Win32_Process -Filter "Name='cmd.exe'" |
            Where-Object { $_.CommandLine -like '*relay-loop.bat*' } |
            ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
        Get-CimInstance Win32_Process -Filter "Name='wscript.exe'" |
            Where-Object { $_.CommandLine -like '*relay_hidden*' } |
            ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
        Say 'forcekill'
    }
    exit
})
$sep = New-Object System.Windows.Forms.ToolStripSeparator
[void]$menu.Items.Add($mOpen)
[void]$menu.Items.Add($sep)
[void]$menu.Items.Add($mExit)
$script:menu = $menu

New-TrayIcon
$script:trayHwnd = [TrayWin]::FindWindow('Shell_TrayWnd', $null)
Say ('ready icon=' + $ico.Width + 'x' + $ico.Height)

$script:last = [DateTime]::Now
$script:miss = 0
while ($true) {
    [System.Windows.Forms.Application]::DoEvents()
    Start-Sleep -Milliseconds 120
    if (([DateTime]::Now - $script:last).TotalSeconds -gt 5) {
        $script:last = [DateTime]::Now
        $alive = $false
        try {
            $c = New-Object System.Net.Sockets.TcpClient
            $iar = $c.BeginConnect('127.0.0.1', $Port, $null, $null)
            if ($iar.AsyncWaitHandle.WaitOne(600)) { $c.EndConnect($iar); $alive = $true }
            $c.Close()
        } catch { $alive = $false }
        if ($alive) { $script:miss = 0 } else { $script:miss = $script:miss + 1 }
        if ($script:miss -ge 3) { break }
        $h = [TrayWin]::FindWindow('Shell_TrayWnd', $null)
        if ($h -ne $script:trayHwnd) {
            $script:trayHwnd = $h
            Start-Sleep -Milliseconds 900
            New-TrayIcon
            Say 'readd'
        }
    }
}
if ($script:ni -ne $null) { try { $script:ni.Visible = $false; $script:ni.Dispose() } catch {} }
"""


def ascii_icon(src: str) -> str:
    """快捷方式和托盘都只认 C 盘纯 ASCII 路径的 ico，复制过去再用。"""
    try:
        if not os.path.exists(ASCII_ICON_FILE) and os.path.exists(src):
            shutil.copyfile(src, ASCII_ICON_FILE)
        return ASCII_ICON_FILE
    except OSError:
        return src


class Tray:
    def __init__(self, icon_path: str, tip: str, port: int = 7865,
                 on_open=None, on_exit=None):
        self.icon_path = ascii_icon(icon_path)
        self.tip = tip[:63]
        self.port = port
        self.on_open = on_open
        self.on_exit = on_exit
        self.ok = False
        self.err = ""
        self.info = ""
        self.pid = 0
        self._stop = threading.Event()

    # ── 准备阶段：把带默认值的脚本落盘、清空事件文件 ──
    def prepare(self) -> bool:
        try:
            if not os.path.exists(HOST):
                self.err = "缺托盘脚本 tray_host.ps1"
                return False
            with open(EVENTS, "w", encoding="utf-8"):
                pass
            return True
        except OSError as e:
            self.err = "写托盘脚本失败 %r" % (e,)
            return False

    # ── 兜底：没有启动器时自己拉起（图标可能进隐藏区，但有总比没有好）──
    def spawn_fallback(self) -> bool:
        ps = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"),
                          "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
        if not os.path.isfile(ps):
            ps = "powershell"
        try:
            subprocess.Popen('start "" "%s" -NoProfile -ExecutionPolicy Bypass '
                             '-WindowStyle Hidden -File "%s"' % (ps, HOST),
                             shell=True, stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True
        except OSError as e:
            self.err = "拉起托盘失败 %r" % (e,)
            return False

    @staticmethod
    def read_events():
        try:
            with open(EVENTS, "r", encoding="utf-8-sig", errors="replace") as f:
                return [x.strip() for x in f.read().splitlines() if x.strip()]
        except OSError:
            return []

    def wait_ready(self, timeout: float = 45.0) -> bool:
        deadline = time.time() + timeout
        while time.time() < deadline:
            for w in self.read_events():
                if w.startswith("ready"):
                    self.ok = True
                    self.info = w
                    return True
            if self._stop.is_set():
                return False
            time.sleep(0.5)
        return False

    def watch(self) -> None:
        # 按行号去重，不能按内容——同一句 open 会出现很多次
        idx = 0
        while not self._stop.is_set():
            lines = self.read_events()
            for w in lines[idx:]:
                idx += 1
                if w == "exit":
                    if self.on_exit:
                        try:
                            self.on_exit()
                        except Exception:  # noqa: BLE001
                            pass
                    return
                if w == "open":
                    if self.on_open:
                        try:
                            self.on_open()
                        except Exception:  # noqa: BLE001
                            pass
            time.sleep(0.5)

    def stop(self) -> None:
        self._stop.set()
        ps = ("Get-CimInstance Win32_Process -Filter \"Name='powershell.exe'\" | "
              "Where-Object { $_.CommandLine -like '*tray_host.ps1*' "
              "-and $_.CommandLine -notlike '*Get-CimInstance*' } | "
              "ForEach-Object { Stop-Process -Id $_.ProcessId -Force }")
        try:
            subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                           capture_output=True, timeout=25)
        except (OSError, subprocess.SubprocessError):
            pass
