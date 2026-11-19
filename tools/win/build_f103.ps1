param(
    [string]$Repo = 'D:\efw_studio',
    [string]$Uv4 = $env:EFW_UV4,
    [string]$GateRoot = (Join-Path $env:TEMP 'efw_f103_gate')
)

$ErrorActionPreference = 'Stop'

if (-not $Uv4) {
    $Uv4 = 'D:\stm32\Keil\UV4\UV4.exe'
}
if (-not (Test-Path -LiteralPath $Uv4 -PathType Leaf)) {
    throw "UV4.exe not found: $Uv4"
}

# Keep the uvprojx-relative ../../../../efw paths valid without writing into the repo.
if (Test-Path -LiteralPath $GateRoot) {
    Remove-Item -LiteralPath $GateRoot -Recurse -Force
}
New-Item -ItemType Directory -Path $GateRoot | Out-Null
$gateEfw = Join-Path $GateRoot 'efw'
$gateProject = Join-Path $GateRoot 'examples\zhixianxunji\mishiduobao_f103'
New-Item -ItemType Directory -Path (Split-Path -Parent $gateProject) -Force | Out-Null
Copy-Item -LiteralPath (Join-Path $Repo 'efw') -Destination $gateEfw -Recurse
Copy-Item -LiteralPath (Join-Path $Repo 'examples\zhixianxunji\mishiduobao_f103') -Destination $gateProject -Recurse

$projectFile = Join-Path $gateProject 'MDK-ARM\mishiduobao_f103.uvprojx'
$logFile = Join-Path $GateRoot 'f103-ac6.log'
if (-not (Test-Path -LiteralPath $projectFile -PathType Leaf)) {
    throw "Keil project not found: $projectFile"
}

$process = Start-Process -FilePath $Uv4 -ArgumentList @(
    '-b', $projectFile, '-j0', '-o', $logFile
) -Wait -PassThru -NoNewWindow

Write-Output "UV4_EXIT=$($process.ExitCode)"
Write-Output "LOG=$logFile"
Write-Output "PROJECT=$projectFile"

if (-not (Test-Path -LiteralPath $logFile -PathType Leaf)) {
    throw "UV4 did not create a log: $logFile"
}
$logText = Get-Content -LiteralPath $logFile -Raw
$errors = 1
if ($logText -match '(\d+) Error\(s\)') {
    $errors = [int]$Matches[1]
}
if ($logText -match 'Program Size:\s*(.+)') {
    Write-Output "PROGRAM_SIZE=$($Matches[1].Trim())"
}
if ($logText -match 'Target not created') {
    Write-Output 'TARGET_NOT_CREATED=1'
    exit 1
}
Write-Output "ERRORS=$errors"
if ($errors -ne 0) {
    exit 1
}
exit 0
