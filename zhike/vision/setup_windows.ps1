<#
.SYNOPSIS
    setup_windows.ps1 —— Windows 上一键给「视觉模块」装依赖（不需要管理员，不需要 ROS）

.DESCRIPTION
    做四件事：
      1. 找到可用的 Python 3.10+（优先 python，回退 py -3）
      2. 把 numpy<2 / Pillow / mediapipe 装进 <仓库根>\.pydeps
         （不写系统 Python 目录，卸载就是删这一个文件夹）
      3. 下载手部模型 hand_landmarker.task（7.5 MB）并校验大小 + sha256
      4. 跑一遍 --check 体检

.PARAMETER CheckOnly
    只体检，不装任何东西（--check-only）

.PARAMETER Mirror
    pip 镜像源，默认清华。想用官方源：-Mirror https://pypi.org/simple

.PARAMETER Python
    指定解释器路径，例如 -Python "C:\Python312\python.exe"

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File zhike\vision\setup_windows.ps1

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File zhike\vision\setup_windows.ps1 -CheckOnly
#>
[CmdletBinding()]
param(
    [switch]$CheckOnly,
    [string]$Mirror = "https://pypi.tuna.tsinghua.edu.cn/simple",
    [string]$Python = ""
)

$ErrorActionPreference = "Stop"
try { [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12 } catch { }

# ---------- 路径与常量 ----------
$Repo     = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$Deps     = Join-Path $Repo ".pydeps"
$Entry    = Join-Path $Repo "zhike\vision\menu_locator.py"
$ModelDir = Join-Path $Repo "zhike\vision\models"
$Model    = Join-Path $ModelDir "hand_landmarker.task"
$ModelUrl = "https://storage.googleapis.com/mediapipe-models/hand_landmarker/hand_landmarker/float16/1/hand_landmarker.task"
$ModelSize = 7819105
$ModelSha  = "fbc2a30080c3c557093b5ddfc334698132eb341044ccee322ccf8bcf3607cde1"

function Info([string]$m) { Write-Host "  $m" }
function Step([string]$m) { Write-Host "`n== $m ==" -ForegroundColor Cyan }
function Die([string]$m)  { Write-Host "x $m" -ForegroundColor Red; exit 1 }

# ---------- 0/4 环境确认 ----------
Step "0/4 环境确认"

$id = [Security.Principal.WindowsIdentity]::GetCurrent()
$pr = New-Object Security.Principal.WindowsPrincipal($id)
if ($pr.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Write-Host "  ! 当前是「管理员」窗口。管理员创建的文件夹别的程序读不进去，" -ForegroundColor Yellow
    Write-Host "    建议关掉，用普通命令行窗口重跑本脚本。" -ForegroundColor Yellow
}

function Test-Py([string[]]$cmd) {
    try {
        $extra = @()
        if ($cmd.Count -gt 1) { $extra = $cmd[1..($cmd.Count - 1)] }
        $out = & $cmd[0] @extra -c "import sys;print(sys.version.split()[0])" 2>$null
        if ($LASTEXITCODE -eq 0 -and $out) { return $true }
    } catch { }
    return $false
}

function Invoke-Py {
    $extra = @()
    if ($script:PyCmd.Count -gt 1) { $extra = $script:PyCmd[1..($script:PyCmd.Count - 1)] }
    & $script:PyCmd[0] @extra @args
}

$script:PyCmd = $null
if ($Python) {
    $script:PyCmd = @($Python)
    if (-not (Test-Py $script:PyCmd)) { Die "指定的 Python 不可用：$Python" }
} elseif (Test-Py @("python")) {
    $script:PyCmd = @("python")
} elseif (Test-Py @("py", "-3")) {
    $script:PyCmd = @("py", "-3")
} else {
    Die "找不到 Python。装 3.10+ 后勾选 'Add python.exe to PATH'，或用 -Python 指定路径"
}

$ver = (Invoke-Py -c "import sys;print(sys.version.split()[0])" 2>$null | Select-Object -First 1)
Info "python  : $ver  ($($script:PyCmd -join ' '))"
Info "仓库    : $Repo"
Info "依赖目录: $Deps"

# ---------- 1/4 检查 pip ----------
Step "1/4 检查 pip"
$pipOk = $false
try {
    $null = Invoke-Py -m pip --version 2>$null
    if ($LASTEXITCODE -eq 0) { $pipOk = $true }
} catch { }

if ($pipOk) {
    Info "pip 已就绪：$((Invoke-Py -m pip --version 2>$null | Select-Object -First 1))"
} elseif ($CheckOnly) {
    Info "pip 缺失（-CheckOnly 不安装）"
} else {
    Info "pip 缺失，尝试用 ensurepip 补装"
    try { Invoke-Py -m ensurepip --upgrade 2>$null | Out-Null } catch { }
    try { $null = Invoke-Py -m pip --version 2>$null } catch { }
    if ($LASTEXITCODE -ne 0) { Die "pip 装不上。手动执行：$($script:PyCmd -join ' ') -m ensurepip --upgrade" }
    Info "pip 已装好"
}

# ---------- 2/4 安装依赖 ----------
Step "2/4 安装 numpy + Pillow + mediapipe  ->  $Deps"
if ($CheckOnly) {
    Info "跳过安装"
} else {
    if (-not (Test-Path $Deps)) { New-Item -ItemType Directory -Force -Path $Deps | Out-Null }
    $pkgs = @("numpy<2", "Pillow", "mediapipe>=0.10.14,<1.0")
    Invoke-Py -m pip install --upgrade --target $Deps @pkgs -i $Mirror --timeout 60 --retries 5
    if ($LASTEXITCODE -ne 0) {
        Die "pip 安装失败。可换源重试：-Mirror https://pypi.org/simple"
    }
    $mb = [math]::Round(((Get-ChildItem -Recurse -File $Deps | Measure-Object Length -Sum).Sum / 1MB), 1)
    Info "占用 ${mb} MB"
}

# ---------- 3/4 手部模型 ----------
Step "3/4 手部模型 hand_landmarker.task"
if (Test-Path $Model) {
    $have = (Get-FileHash $Model -Algorithm SHA256).Hash.ToLower()
    if ($have -eq $ModelSha) {
        Info "已存在且校验通过：$Model（$((Get-Item $Model).Length) 字节）"
    } else {
        Info "已存在但 sha256 不符（$($have.Substring(0,12))…），将重新下载"
        Remove-Item $Model -Force
    }
} elseif ($CheckOnly) {
    Info "缺失（-CheckOnly 不下载）"
}

if (-not (Test-Path $Model) -and -not $CheckOnly) {
    Info "开始下载 7.5 MB 模型（本仓库不收录，换机器必须重下）"
    if (-not (Test-Path $ModelDir)) { New-Item -ItemType Directory -Force -Path $ModelDir | Out-Null }
    try {
        Invoke-WebRequest -Uri $ModelUrl -OutFile $Model -UseBasicParsing
    } catch {
        Die "下载失败：$($_.Exception.Message)。浏览器能开就手动下载到 $Model"
    }
    $size = (Get-Item $Model).Length
    if ($size -ne $ModelSize) {
        Remove-Item $Model -Force
        Die "下载到 $size 字节，应为 $ModelSize。多半是代理没生效，下到了错误页。"
    }
    $sha = (Get-FileHash $Model -Algorithm SHA256).Hash.ToLower()
    if ($sha -ne $ModelSha) { Remove-Item $Model -Force; Die "sha256 不符：$sha" }
    Info "已下载并校验通过：$size 字节"
}

# ---------- 4/4 体检 ----------
Step "4/4 体检"
# 注意：menu_locator.py --check 即使依赖缺失也返回 0，
# 所以不能看退出码，要扫输出里的失败标记。
$pyExe = $script:PyCmd[0]
$pyPre = @()
if ($script:PyCmd.Count -gt 1) { $pyPre = $script:PyCmd[1..($script:PyCmd.Count - 1)] }
$checkOut = & $pyExe @pyPre $Entry --check 2>&1
$checkOut | ForEach-Object { Write-Host $_ }

$bad = @($checkOut | Where-Object { "$_" -match '(缺失|不可用|没找到 hand_landmarker|mediapipe\s*:\s*None)' })
if ($bad.Count -gt 0) {
    Write-Host "`n！体检未全绿（上面标了「缺失」/ None / 不可用 的行）。" -ForegroundColor Yellow
    Write-Host "  最常见：mediapipe 显示 None —— 多半是 numpy 2.x 与 mediapipe 混用。" -ForegroundColor Yellow
    Write-Host "  处理：重跑本脚本（会自动装 numpy<2 进 .pydeps）；仍不行就删掉 .pydeps 重来。" -ForegroundColor Yellow
    exit 1
}

Write-Host "`n体检全绿。下一步（不需要相机、不需要图片）：" -ForegroundColor Green
Write-Host "  $($script:PyCmd -join ' ') zhike\vision\menu_locator.py --selftest"
Write-Host "  $($script:PyCmd -join ' ') zhike\vision\slots.py --selfcheck"
