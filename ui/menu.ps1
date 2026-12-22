param([int]$X = 0, [int]$Y = 0)

Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
[System.Windows.Forms.Application]::EnableVisualStyles()

$Root     = Split-Path $PSScriptRoot -Parent
$Log      = Join-Path $PSScriptRoot 'tray.events'
$Launcher = Join-Path $Root '配置\启动网课UI.vbs'
$Port     = 7865

function Say([string]$w) {
    try { Add-Content -LiteralPath $Log -Value $w -Encoding UTF8 -ErrorAction SilentlyContinue } catch {}
}

Add-Type -TypeDefinition @'
using System;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Windows.Forms;
public class ModernRenderer : ToolStripProfessionalRenderer {
  public ModernRenderer() : base(new ModernColors()) { }
  protected override void OnRenderToolStripBackground(ToolStripRenderEventArgs e) {
    e.Graphics.Clear(Color.White);
  }
  protected override void OnRenderToolStripBorder(ToolStripRenderEventArgs e) { }
  protected override void OnRenderMenuItemBackground(ToolStripItemRenderEventArgs e) {
    var g = e.Graphics;
    g.SmoothingMode = SmoothingMode.AntiAlias;
    var r = new Rectangle(4, 1, e.Item.Width - 8, e.Item.Height - 2);
    using (var path = Round(r, 8)) {
      if (e.Item.Selected) { using (var b = new SolidBrush(Color.FromArgb(243, 244, 247))) g.FillPath(b, path); }
      else { g.FillPath(Brushes.White, path); }
    }
  }
  protected override void OnRenderItemText(ToolStripItemTextRenderEventArgs e) {
    e.TextColor = Color.FromArgb(28, 28, 32);
    base.OnRenderItemText(e);
  }
  static GraphicsPath Round(Rectangle r, int rad) {
    var p = new GraphicsPath();
    int d = rad * 2;
    p.AddArc(r.X, r.Y, d, d, 180, 90);
    p.AddArc(r.Right - d, r.Y, d, d, 270, 90);
    p.AddArc(r.Right - d, r.Bottom - d, d, d, 0, 90);
    p.AddArc(r.X, r.Bottom - d, d, d, 90, 90);
    p.CloseFigure();
    return p;
  }
}
public class ModernColors : ProfessionalColorTable {
  public override Color MenuItemSelected { get { return Color.FromArgb(243, 244, 247); } }
  public override Color MenuItemBorder { get { return Color.White; } }
  public override Color ToolStripDropDownBackground { get { return Color.White; } }
  public override Color ImageMarginGradientBegin { get { return Color.White; } }
  public override Color ImageMarginGradientMiddle { get { return Color.White; } }
  public override Color ImageMarginGradientEnd { get { return Color.White; } }
}
'@

$menu = New-Object System.Windows.Forms.ContextMenuStrip
$menu.Renderer = New-Object ModernRenderer
$menu.BackColor = [System.Drawing.Color]::White
$menu.ShowImageMargin = $false
$menu.ShowCheckMargin = $false
$menu.Font = New-Object System.Drawing.Font('Microsoft YaHei UI', 10)
$menu.Padding = New-Object System.Windows.Forms.Padding(4)
$menu.DropShadowEnabled = $true

$iOpen = New-Object System.Windows.Forms.ToolStripMenuItem('打开控制台')
$iOpen.Padding = New-Object System.Windows.Forms.Padding(12, 6, 12, 6)
$iOpen.add_Click({
    Say 'click:open'
    $menu.Close()
    try {
        $sh = New-Object -ComObject WScript.Shell
        if (-not $sh.AppActivate('网课控制台')) {
            Start-Process -FilePath 'wscript.exe' -ArgumentList ('"' + $Launcher + '"')
        }
    } catch { Say ('ERR ' + $_.Exception.Message) }
    [System.Windows.Forms.Application]::Exit()
})

$iExit = New-Object System.Windows.Forms.ToolStripMenuItem('退出')
$iExit.Padding = New-Object System.Windows.Forms.Padding(12, 6, 12, 6)
$iExit.add_Click({
    Say 'click:exit'
    $menu.Close()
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
    [System.Windows.Forms.Application]::Exit()
})

[void]$menu.Items.Add($iOpen)
[void]$menu.Items.Add($iExit)

$menu.add_Closed({ [System.Windows.Forms.Application]::Exit() })

Say 'menu:shown'
$menu.Show((New-Object System.Drawing.Point($X, $Y)))
[System.Windows.Forms.Application]::Run($menu)
