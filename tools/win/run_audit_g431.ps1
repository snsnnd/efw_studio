# run_audit_g431.ps1 — Windows wrapper for tools\audit_g431_release.py.
#
# WHY A WRAPPER: the audit script is cross-platform Python, but it shells out to
# `make` (isolated build step + `make -pn` flag dump). This Windows host has no
# make or mingw32-make, so running it natively fails with
# FileNotFoundError [WinError 2] (evidence captured in ENV_STATUS.md).
# WSL2 has GNU make + an ARM toolchain (10.3.1) and sees D: at /mnt/d, so this
# wrapper runs the UNMODIFIED audit script under WSL. The JSON report is written
# back to D:\efw_studio\.audit\g431-audit.json.
#
# Usage:  pwsh -NoProfile -File D:\efw_studio\tools\win\run_audit_g431.ps1
# Exit code is propagated from the audit script (0 = manifest match, 2 = mismatch).

$ErrorActionPreference = 'Stop'

$Root = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$auditPy = '/mnt/d/efw_studio/tools/audit_g431_release.py'
$report  = '/mnt/d/efw_studio/.audit/g431-audit.json'

$py = (wsl.exe -e which python3 2>$null | ForEach-Object { $_.Trim() })
if ([string]::IsNullOrWhiteSpace($py)) { throw 'run_audit_g431: python3 not found in WSL' }

Write-Host "[audit] running under WSL ($py), root=$Root"
& wsl.exe -e $py $auditPy '--json-report' $report
$code = $LASTEXITCODE
Write-Host "[audit] exit=$code (0=match, 2=mismatch; release.sha256 untouched)"
exit $code
