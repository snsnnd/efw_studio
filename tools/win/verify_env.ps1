# Verify the toolchain that activate.ps1 provides (python/pyocd/pyserial + ARM binutils).
# Usage: pwsh -NoProfile -File D:\efw_studio\tools\win\verify_env.ps1

. (Join-Path $PSScriptRoot 'activate.ps1')

$fail = 0
function Check([string]$name, [scriptblock]$block) {
    Write-Host "--- $name ---"
    & $block
    if ($LASTEXITCODE -ne 0) { Write-Host "FAIL: $name"; $script:fail = 1 }
}

Check 'python'      { python --version }
Check 'pyocd'       { pyocd --version }
Check 'pyserial'    { python -c "import serial; print('pyserial', serial.__version__)" }
Check 'arm-gcc'     { arm-none-eabi-gcc --version }
Check 'arm-nm'      { arm-none-eabi-nm --version | Select-Object -First 1 }
Check 'arm-objcopy' { arm-none-eabi-objcopy --version | Select-Object -First 1 }
Check 'arm-size'    { arm-none-eabi-size --version | Select-Object -First 1 }

Write-Host "--- pyocd list (probe visibility) ---"
pyocd list
Write-Host "[verify_env] done, fail=$fail"
exit $fail
