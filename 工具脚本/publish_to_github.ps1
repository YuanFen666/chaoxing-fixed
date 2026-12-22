<#
  publish_to_github.ps1 —— 把本地「网课」项目安全地同步到 GitHub
  ------------------------------------------------------------------
  设计原则：白名单拷贝（只拷源码/脚本/界面/文档），绝不整目录上传。
  默认只暂存到临时 clone，不加 -Push 不会提交、不会推送。

  用法：
    powershell -ExecutionPolicy Bypass -File 工具脚本\publish_to_github.ps1
    powershell -ExecutionPolicy Bypass -File 工具脚本\publish_to_github.ps1 -Push -Message "feat: xxx"
#>
param(
  [switch]$Push,
  [string]$RepoUrl = "https://github.com/YuanFen666/chaoxing-fixed.git",
  [string]$Branch  = "main",
  [string]$Message = "chore: sync from local workspace"
)

$ErrorActionPreference = 'Stop'
$Work  = Split-Path -Parent $PSScriptRoot
$Stage = Join-Path $env:TEMP "chaoxing_publish\repo"
$utf8  = New-Object System.Text.UTF8Encoding($false)
$userMark = -join ([int[]](49,49,57,55,55) | ForEach-Object { [char]$_ })
$deskMark = 'Desktop' + [char]92 + [string][char]0x7f51 + [char]0x8bfe

function Write-Step([string]$m) { Write-Host "==> $m" -ForegroundColor Cyan }

function Copy-Filtered {
  param([string]$Src, [string]$Dst, [string]$DirRegex, [string]$FileRegex)
  if (-not (Test-Path -LiteralPath $Src)) { throw "source missing: $Src" }
  $srcFull = (Resolve-Path -LiteralPath $Src).Path
  Get-ChildItem -LiteralPath $srcFull -Recurse -File -Force | ForEach-Object {
    $rel = $_.FullName.Substring($srcFull.Length + 1)
    if ($DirRegex -and $rel -match $DirRegex) { return }
    if ($FileRegex -and $_.Name -match $FileRegex) { return }
    $to = Join-Path $Dst $rel
    $dir = Split-Path -Parent $to
    if (-not (Test-Path -LiteralPath $dir)) { New-Item -ItemType Directory -Path $dir -Force | Out-Null }
    Copy-Item -LiteralPath $_.FullName -Destination $to -Force
  }
}

function Copy-One([string]$Src, [string]$Dst) {
  if (-not (Test-Path -LiteralPath $Src)) { throw "source missing: $Src" }
  $dir = Split-Path -Parent $Dst
  if (-not (Test-Path -LiteralPath $dir)) { New-Item -ItemType Directory -Path $dir -Force | Out-Null }
  Copy-Item -LiteralPath $Src -Destination $Dst -Force
}

# ---------------------------------------------------------------------------
# 1. 重新克隆到临时目录（只动临时 clone，不动本地工作区）
# ---------------------------------------------------------------------------
Write-Step "克隆 $RepoUrl ($Branch) 到临时目录"
$parent = Split-Path -Parent $Stage
if (-not (Test-Path -LiteralPath $parent)) { New-Item -ItemType Directory -Path $parent -Force | Out-Null }
if (Test-Path -LiteralPath $Stage) { Remove-Item -LiteralPath $Stage -Recurse -Force }
& git clone --quiet --branch $Branch --single-branch $RepoUrl $Stage
if ($LASTEXITCODE -ne 0) { throw "git clone failed" }

# ---------------------------------------------------------------------------
# 2. 白名单拷贝
# ---------------------------------------------------------------------------
Write-Step "拷贝主程序源码（排除构建产物/日志/备份/运行态）"
$srcDirRe = '(^|\\)(build[^\\]*|dist[^\\]*|__pycache__|logs|\.venv|venv)(\\|$)'
$srcFileRe = '(\.bak|\.pyc$|\.pyo$|\.exe$|\.log$|\.log\.txt$|\.out\.txt$|^cookies\.txt$|^cache\.json$|^exam_state\.json$|^config\.ini$|^answer_key\.json$|^probe_anevol\.py$)'
Copy-Filtered "$Work\源码\chaoxing-fixed" "$Stage\源码\chaoxing-fixed" $srcDirRe $srcFileRe

Write-Step "拷贝 anevol-bridge"
Copy-Filtered "$Work\源码\anevol-bridge" "$Stage\源码\anevol-bridge" '(^|\\)(__pycache__|logs)(\\|$)' '(\.bak|\.pyc$|\.exe$|\.log$|^cookies\.txt$|^anevol_token\.txt$|^config\.ini$)'

Write-Step "拷贝工具脚本（显式白名单：只拷运行所需与通用工具）"
$toolFiles = @(
  'ai-failover.example.json', 'ai-failover.mjs',
  'harvest_answer_key.py', 'verify_exe_modules.py',
  'relay-loop.bat', 'relay_hidden.vbs',
  'publish_to_github.ps1'
)
foreach ($f in $toolFiles) { Copy-One "$Work\工具脚本\$f" "$Stage\工具脚本\$f" }

Write-Step "拷贝网课控制台 ui/（显式白名单）"
$uiFiles = @(
  'server.py', 'make_icon_v2.py',
  'menu_wpf.ps1', 'tray_host.ps1', 'tray.py', 'tray_launch.vbs',
  'static\index.html', 'static\style.css', 'static\app.js', 'static\icon.ico',
  'static\icon-256.png', 'static\icon-512.png', 'static\icon-1024.png'
)
foreach ($f in $uiFiles) { Copy-One "$Work\ui\$f" "$Stage\ui\$f" }
Copy-One "$Work\配置\启动网课UI.vbs" "$Stage\ui\启动控制台.vbs"

Write-Step "拷贝顶层文档"
Copy-One "$Work\README.md" "$Stage\README.md"
Copy-One "$Work\.gitignore" "$Stage\.gitignore"
# 远端独有的 start_chaoxing.bat / config.ini.example / LICENSE 保留不动

# 清理远端历史遗留与已下线的实验脚本（本地原件保留，只是不再发布）
$legacy = @(
  '源码/chaoxing-fixed/logs', '源码/chaoxing-fixed/exam_state.json',
  '源码/chaoxing-fixed/answer_key.json', '源码/chaoxing-fixed/probe_anevol.py',
  'ui/icon_candidates.py', 'ui/make_icon.py', 'ui/menu.ps1', 'ui/shot-window.ps1',
  '工具脚本/ab_answer_style.py', '工具脚本/ab_consistency.py', '工具脚本/ab_multi_choice.py',
  '工具脚本/ab_multi_prompt.py', '工具脚本/ab_thinking.py', '工具脚本/analyze_concurrency.py',
  '工具脚本/analyze_startup.py', '工具脚本/analyze_tiku_hits.py', '工具脚本/analyze_wrong_answers.py',
  '工具脚本/anevol_quickcheck.py', '工具脚本/bat_patch_course_status.json', '工具脚本/bat_patch_mode4.json',
  '工具脚本/bat_patch_mode4b.json', '工具脚本/bat_patch_star.json', '工具脚本/bench_bailian.py',
  '工具脚本/bench_bailian_choice.py', '工具脚本/compare_models.py', '工具脚本/compare_tiku_vs_ai.py',
  '工具脚本/patch_bat.ps1', '工具脚本/probe-watch.mjs', '工具脚本/probe_anevol.py', '工具脚本/probe_bailian.py',
  '工具脚本/probe_bailian_thinking.py', '工具脚本/probe_exam.py', '工具脚本/probe_result.txt',
  '工具脚本/quality-ab.mjs', '工具脚本/real_exam_save_request.txt', '工具脚本/test_ai_pipeline.py'
)
foreach ($path in $legacy) {
  & git -C $Stage rm -r -f --quiet --ignore-unmatch -- $path
  if ($LASTEXITCODE -ne 0) { throw "git rm failed: $path" }
}

# ---------------------------------------------------------------------------
# 3. 脱敏（只改临时 clone，不改本地）
# ---------------------------------------------------------------------------
Write-Step "脱敏 anevol-bridge 的内置 token"
$p = Join-Path $Stage '源码\anevol-bridge\anevol_bridge.py'
$t = [System.IO.File]::ReadAllText($p, [System.Text.Encoding]::UTF8)
$t = [regex]::Replace($t, 'ANEVOL_TOKEN\s*=\s*"[^"]*"', 'ANEVOL_TOKEN = ""  # 留空：改读环境变量 ANEVOL_TOKEN 或同目录 anevol_token.txt，勿把真实 token 提交到仓库')
[System.IO.File]::WriteAllText($p, $t, $utf8)
$p = Join-Path $Stage '源码\anevol-bridge\_diag.py'
$t = [System.IO.File]::ReadAllText($p, [System.Text.Encoding]::UTF8)
$t = [regex]::Replace($t, 'TOKEN\s*=\s*"[^"]*"', 'TOKEN = "在此填写你自己的 ANEVOL token"')
[System.IO.File]::WriteAllText($p, $t, $utf8)

# ---------------------------------------------------------------------------
# 4. 密钥闸门
# ---------------------------------------------------------------------------
Write-Step "从本地配置提取真实凭据（只用于比对，不打印明文）"
$secrets = New-Object System.Collections.Generic.List[string]
$cfgPath = Join-Path $Work '配置\config.ini'
if (Test-Path -LiteralPath $cfgPath) {
  $inAcc = $false
  foreach ($line in [System.IO.File]::ReadAllLines($cfgPath, [System.Text.Encoding]::UTF8)) {
    if ($line -match '^\s*\[(.+?)\]\s*$') { $inAcc = ($Matches[1] -eq 'accounts'); continue }
    if ($inAcc -and $line -match '^\s*(\d{11})\s*=\s*(.+?)\s*$') {
      if ($Matches[1].Length -ge 6) { $secrets.Add($Matches[1]) }
      if ($Matches[2].Length -ge 6) { $secrets.Add($Matches[2]) }
    } elseif ($line -match '^\s*(username|password|tokens|key|siliconflow_key|icodef_authorization|sendkey|send_key)\s*=\s*(.+?)\s*$') {
      if ($Matches[2].Length -ge 6) { $secrets.Add($Matches[2]) }
    }
  }
}
$secrets = @($secrets | Sort-Object -Unique)
Write-Host "    已收集 $($secrets.Count) 个真实凭据值用于比对"

$binaryExt = @('.png', '.ico', '.jpg', '.jpeg', '.gif', '.zip', '.exe', '.pyc', '.woff', '.woff2', '.ttf', '.pdf')
$allowedPhones = @('13000000000', '13800000000', '13800138000', '13900000000', '13700000000')
$rules = [ordered]@{
  'hex64'   = '\b[0-9a-fA-F]{64}\b'
  'sk-key'  = 'sk-[A-Za-z0-9_.\-]{20,}'
  'nvapi'   = 'nvapi-[A-Za-z0-9_\-]{10,}'
  'literal' = '(?i)\b(password|passwd|pwd|token|secret|api_?key)\s*[:=]\s*["''][^"''\s]{8,}["'']'
}
$violations = New-Object System.Collections.Generic.List[string]
$files = Get-ChildItem -LiteralPath $Stage -Recurse -File -Force | Where-Object {
  $_.FullName -notmatch '\\\.git\\' -and $binaryExt -notcontains $_.Extension.ToLower() -and $_.Length -lt 3MB
}
foreach ($f in $files) {
  $rel = $f.FullName.Substring($Stage.Length + 1)
  if ($f.Name -match '^(cookies\.txt|config\.ini|anevol_token\.txt|ai-failover\.json|\.nvidia-key\.txt|\.ms-token\.txt|cache\.json|exam_state\.json|relay-mode\.txt)$' -or
      $f.Name -match '\.bak|\.log$|\.pyc$|\.exe$' -or $rel -match '\\(监视|logs|__pycache__|cards_dump)\\' -or $rel -match '(^|\\)(build[^\\]*|dist[^\\]*)\\') {
    $violations.Add("FORBIDDEN-FILE  $rel")
    continue
  }
  $txt = [System.IO.File]::ReadAllText($f.FullName, [System.Text.Encoding]::UTF8)
  foreach ($s in $secrets) { if ($txt.Contains($s)) { $violations.Add("REAL-CREDENTIAL $rel") ; break } }
  if ($txt.Contains('C:\Users\' + $userMark) -or $txt.Contains($deskMark)) { $violations.Add("LOCAL-PATH     $rel") }
  if ($rel -notmatch 'resource\\font_map_table\.json$') {
    $n = 0
    foreach ($line in [System.IO.File]::ReadLines($f.FullName)) {
      $n++
      foreach ($k in $rules.Keys) { if ($line -match $rules[$k]) { $violations.Add("RULE:$k $rel`:$n") } }
      if ($line -notmatch 'resource\\font_map_table\.json$') {
        foreach ($m in [regex]::Matches($line, '(?<!\d)1[3-9]\d{9}(?!\d)')) {
          if ($allowedPhones -notcontains $m.Value) { $violations.Add("PHONE $rel`:$n") }
        }
      }
    }
  }
}
if ($violations.Count -gt 0) {
  Write-Host "密钥/隐私闸门拦截：发现 $($violations.Count) 处问题，未提交。" -ForegroundColor Red
  $violations | Sort-Object -Unique | Select-Object -First 50 | ForEach-Object { Write-Host "    $_" }
  exit 1
}
Write-Host "    闸门通过：无真实凭据、无禁用文件、无本机路径" -ForegroundColor Green

# ---------------------------------------------------------------------------
# 5. 暂存 + 提交/推送
# ---------------------------------------------------------------------------
& git -C $Stage add -A
$status = & git -C $Stage status --porcelain
if (-not $status) { Write-Host "没有需要提交的改动。" -ForegroundColor Yellow; exit 0 }
Write-Host "变更预览：" -ForegroundColor Yellow
& git -C $Stage diff --cached --stat
if (-not $Push) {
  Write-Host "`n[暂存模式] 未提交、未推送。检查无误后加 -Push 重新运行。" -ForegroundColor Yellow
  exit 0
}
Write-Step "提交并推送到 $Branch"
& git -C $Stage commit -m $Message
if ($LASTEXITCODE -ne 0) { throw "git commit failed" }
& git -C $Stage push origin $Branch
if ($LASTEXITCODE -ne 0) { throw "git push failed" }
& git -C $Stage log -1 --oneline
Write-Host "推送完成。" -ForegroundColor Green
