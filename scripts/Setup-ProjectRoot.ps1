param(
    [string]$SourcePath = (Split-Path -Parent $PSScriptRoot),
    [string]$ProjectRoot = (Join-Path $env:USERPROFILE 'Documents\git\Bilibili_describe')
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$source = (Resolve-Path -LiteralPath $SourcePath).ProviderPath.TrimEnd('\')
$destination = [IO.Path]::GetFullPath($ProjectRoot).TrimEnd('\')
if ($source.Equals($destination, [StringComparison]::OrdinalIgnoreCase)) {
    throw '源工程与目标工程相同，无需部署。'
}
if (-not (Test-Path -LiteralPath (Join-Path $source '.git'))) {
    throw '源路径不是本项目的 Git 工作目录。'
}
if (-not (Test-Path -LiteralPath (Join-Path $source 'bili_describe\cli.py'))) {
    throw '找不到源程序 bili_describe\cli.py。'
}
$git = (Get-Command git -ErrorAction Stop).Source
$tracked = @(& $git -C $source ls-files)
if ($LASTEXITCODE -ne 0 -or $tracked.Count -eq 0) { throw '无法读取源工程文件清单。' }

# Preflight every file before making changes. Existing user files are never overwritten.
foreach ($relative in $tracked) {
    if ([IO.Path]::IsPathRooted($relative) -or $relative -match '(^|[\/])\.\.([\/]|$)') {
        throw "不安全的文件路径：$relative"
    }
    if ($relative -eq '.env' -or $relative -match '^(runs|test|inputs|dist)[\/]') {
        throw "源 Git 清单包含私有数据，停止部署：$relative"
    }
    $from = Join-Path $source $relative
    $to = Join-Path $destination $relative
    if (Test-Path -LiteralPath $to) {
        if ((Get-FileHash -LiteralPath $from).Hash -ne (Get-FileHash -LiteralPath $to).Hash) {
            throw "目标中已有不同内容，为避免覆盖已停止：$relative"
        }
    }
}

New-Item -ItemType Directory -Path $destination -Force | Out-Null
foreach ($relative in $tracked) {
    $from = Join-Path $source $relative
    $to = Join-Path $destination $relative
    if (-not (Test-Path -LiteralPath $to)) {
        New-Item -ItemType Directory -Path (Split-Path -Parent $to) -Force | Out-Null
        Copy-Item -LiteralPath $from -Destination $to
    }
}

$gitDestination = Join-Path $destination '.git'
if (-not (Test-Path -LiteralPath $gitDestination)) {
    Copy-Item -LiteralPath (Join-Path $source '.git') -Destination $gitDestination -Recurse
}

# Keep the locally configured key local. Preserve any existing target .env.
$localConfig = Join-Path $source '.env'
$targetConfig = Join-Path $destination '.env'
if ((Test-Path -LiteralPath $localConfig) -and -not (Test-Path -LiteralPath $targetConfig)) {
    Copy-Item -LiteralPath $localConfig -Destination $targetConfig
}
$quotaSource = Join-Path $source 'quota.local.json'
$quotaTarget = Join-Path $destination 'quota.local.json'
if ((Test-Path -LiteralPath $quotaSource) -and -not (Test-Path -LiteralPath $quotaTarget)) {
    Copy-Item -LiteralPath $quotaSource -Destination $quotaTarget
}

# Seed the completed real-video job into the default runs folder to avoid a paid rerun.
$realTests = Join-Path $source 'runs\real-test'
if (Test-Path -LiteralPath $realTests) {
    foreach ($run in (Get-ChildItem -LiteralPath $realTests -Directory)) {
        $stateFile = Join-Path $run.FullName 'status.json'
        if (-not (Test-Path -LiteralPath $stateFile)) { continue }
        $state = Get-Content -LiteralPath $stateFile -Raw -Encoding UTF8 | ConvertFrom-Json
        if ($state.state -ne 'completed' -or (Test-Path -LiteralPath (Join-Path $run.FullName '.running'))) {
            continue
        }
        $runTarget = Join-Path (Join-Path $destination 'runs') $run.Name
        if (-not (Test-Path -LiteralPath $runTarget)) {
            New-Item -ItemType Directory -Path (Split-Path -Parent $runTarget) -Force | Out-Null
            Copy-Item -LiteralPath $run.FullName -Destination $runTarget -Recurse
        }
    }
}

$actualRoot = (& $git -C $destination rev-parse --show-toplevel)
if ($LASTEXITCODE -ne 0) { throw '目标 Git 根目录验证失败。' }
$actualRoot = [IO.Path]::GetFullPath($actualRoot).TrimEnd('\')
if (-not $actualRoot.Equals($destination, [StringComparison]::OrdinalIgnoreCase)) {
    throw '实际 Git 根目录与指定目录不一致。'
}
Write-Host "已部署，Git 根目录：$destination" -ForegroundColor Green
Write-Host '现有 test 文件夹已保留；未创建 workspace 子目录。'
Write-Host '本地 API 配置已就绪（如源目录存在），未显示密钥。'
Write-Host '已完成的视频测试结果与缓存也会复制到 runs，避免重复付费识别。'
& $git -C $destination status --short --branch
Write-Host "下一步：在 $destination 中运行 python -m bili_describe doctor"
