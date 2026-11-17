# 恢复 Linux 侧的原生预编译包，让 WSL 与 Windows 共用同一份 node_modules。
# 原因：在 Windows 上执行 npm install 会移除 Linux 平台的 @rollup/@esbuild 包，
#       随后 WSL 里的 vite 会报 Cannot find module @rollup/rollup-linux-x64-gnu。
# 用法：pwsh -NoProfile -File D:\efw_studio\tools\win\restore-linux-node.ps1

$ErrorActionPreference = 'Stop'

$Root = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$rollupVersion = (Get-Content (Join-Path $Root 'node_modules\rollup\package.json') -Raw | ConvertFrom-Json).version
$esbuildVersion = (Get-Content (Join-Path $Root 'node_modules\esbuild\package.json') -Raw | ConvertFrom-Json).version

$tmp = Join-Path $env:TEMP "efw-node-linux-$PID"
New-Item -ItemType Directory -Force $tmp | Out-Null
try {
    $pkgs = @(
        @{ name = '@rollup/rollup-linux-x64-gnu'; ver = $rollupVersion; dest = 'node_modules\@rollup\rollup-linux-x64-gnu' },
        @{ name = '@rollup/rollup-linux-x64-musl'; ver = $rollupVersion; dest = 'node_modules\@rollup\rollup-linux-x64-musl' },
        @{ name = '@esbuild/linux-x64'; ver = $esbuildVersion; dest = 'node_modules\@esbuild\linux-x64' }
    )
    foreach ($p in $pkgs) {
        $target = Join-Path $Root $p.dest
        if (Test-Path -LiteralPath $target) {
            Write-Host "[skip] $($p.name) 已存在"
            continue
        }
        $tgz = (npm pack "$($p.name)@$($p.ver)" --pack-destination $tmp --silent 2>$null | Select-Object -Last 1)
        $out = Join-Path $tmp ([IO.Path]::GetFileNameWithoutExtension($tgz))
        New-Item -ItemType Directory -Force $out | Out-Null
        tar -xzf (Join-Path $tmp $tgz) -C $out
        New-Item -ItemType Directory -Force (Split-Path $target) | Out-Null
        Move-Item (Join-Path $out 'package') $target
        Write-Host "[ok] $($p.name)"
    }
}
finally {
    Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue
}
