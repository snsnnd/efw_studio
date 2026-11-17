# efw Windows HIL host environment activation. Dot-source in the current session:
#   . D:\efw_studio\tools\win\activate.ps1
# or run a one-shot session:
#   pwsh -NoProfile -File D:\efw_studio\tools\win\verify_env.ps1
#
# Adds to PATH (PREPEND, idempotent) so these win over older user-level copies
# such as C:\Users\sdfg\.local\bin\pyocd.exe (0.45.1):
#   1. D:\efw_studio\.venv-win\Scripts   (pyocd 0.46.0, pyserial 3.5, python 3.12)
#   2. STM32Cube ARM GNU toolchain bin    (arm-none-eabi-gcc 13.3.1 +st.9)
#
# NOTE: this only sets PATH in the current PowerShell session; it never edits the
# machine/user environment and never touches drivers or protected manifests.

$ErrorActionPreference = 'Stop'

# tools\win -> tools -> workspace root
$Root = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$VenvScripts = Join-Path $Root '.venv-win\Scripts'
$ArmBin = 'C:\Users\sdfg\AppData\Local\stm32cube\bundles\gnu-tools-for-stm32\13.3.1+st.9\bin'

$newPaths = @()
foreach ($p in @($VenvScripts, $ArmBin)) {
    if (-not (Test-Path $p)) { throw "activate.ps1: required path missing: $p" }
    $newPaths += $p
}
# Prepend the wanted paths, dropping any stale duplicates of them, and keep the rest.
$rest = @($env:PATH -split ';' | Where-Object { $_ -and ($newPaths -notcontains $_) })
$env:PATH = (($newPaths + $rest) -join ';')

# 让 uv 在本会话使用 .venv-win：WSL 的 .venv 里有 lib64 符号链接，uv 在 Windows 上删不掉它。
$env:UV_PROJECT_ENVIRONMENT = Join-Path $Root '.venv-win'

Write-Host "[efw-win] PATH += $VenvScripts"
Write-Host "[efw-win] PATH += $ArmBin"
Write-Host "[efw-win] UV_PROJECT_ENVIRONMENT = $env:UV_PROJECT_ENVIRONMENT"
