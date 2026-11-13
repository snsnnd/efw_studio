# build_g431.ps1 — NATIVE WINDOWS MIRROR of examples\stm32_g431_cmd_demo\Makefile "all" target.
#
# IMPORTANT: this is a faithful *mirror* of the Makefile (same CFLAGS/LDFLAGS/
# source order/size budgets), NOT a replacement for `make`. It exists because
# Windows has no make/mingw32-make in this environment. It uses the local
# STM32Cube ARM GNU toolchain (13.3.1+st.9), so artifact hashes from this
# script are only comparable to the manifest when the same toolchain revision
# was used to produce the manifest.
#
# Usage:
#   pwsh -NoProfile -File D:\efw_studio\tools\win\build_g431.ps1            # build into <demo>\build (default, like `make`)
#   pwsh -NoProfile -File ... -BuildDir build-win-check                     # isolated build dir
#   pwsh -NoProfile -File ... -NoHashCheck                                  # skip manifest comparison
#
# It NEVER flashes hardware and NEVER writes release.sha256.

param(
    [string]$BuildDir = 'build',
    [switch]$NoHashCheck,
    [switch]$NoClean
)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'activate.ps1')

$Root = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$Target = Join-Path $Root 'examples\stm32_g431_cmd_demo'
$Build = if ((Resolve-Path $BuildDir -Relative -ErrorAction SilentlyContinue) -or $([System.IO.Path]::IsPathRooted($BuildDir))) { $BuildDir } else { Join-Path $Target $BuildDir }
if (-not (Test-Path $Build -PathType Container)) { New-Item -ItemType Directory -Force $Build | Out-Null }

# --- Exact Makefile variables (lines 16-25, 50-58, 59-62) ---
$CPU = '-mcpu=cortex-m4 -mthumb -mfloat-abi=soft'
$DEFINES = @('-DUSE_STM32_HAL=1','-DSTM32G431xx','-DEFW_ENABLE_COMM=0','-DEFW_ENABLE_MODULE=0','-DEFW_ENABLE_SENSOR=0','-DEFW_ENABLE_ACTUATOR=0','-DEFW_ENABLE_ALGORITHM=0','-DEFW_ENABLE_STATE_MACHINE=0','-DEFW_ENABLE_DEBUG=0','-DEFW_ENABLE_LITETUNE=0')
$EfwInclude = (Join-Path $Root 'efw\include')
$INCLUDES = @('-ICore/Inc', "-I$($EfwInclude -replace '\\','/')", '-IDrivers/CMSIS/Include', '-IDrivers/CMSIS/Device/ST/STM32G4xx/Include', '-IDrivers/STM32G4xx_HAL_Driver/Inc', '-I.')
$CFLAGS = @($CPU.Split(' '), '-std=c11','-ffunction-sections','-fdata-sections','-fno-common','-Wall','-Wextra','-Wpedantic','-Os') + $DEFINES + $INCLUDES
$LDFLAGS = @($CPU.Split(' '), '-TSTM32G431RBT6.ld', '-Wl,--gc-sections', "-Wl,-Map=$Build/efw_g431_cmd_demo.map", '--specs=nano.specs','--specs=nosys.specs','-Wl,--print-memory-usage')

# --- Sources in exact Makefile order (CORE_SOURCES then HAL_SOURCES) ---
$Sources = @(
    'Core\Src\main.c','Core\Src\target_perf.c','Core\Src\target_lcd_diag.c','Core\Src\target_stress_diag.c','Core\Src\target_watchdog.c','Core\Src\efw_stm32_platform.c','Core\Src\stm32g4xx_hal_msp.c','Core\Src\stm32g4xx_it.c','Core\Src\startup_stm32g431xx.c',
    '..\..\efw\src\efw_all.c', '..\..\efw\src\hal\hal_adapter_stm32.c', # EFW_ROOT = abspath ../../efw (relative to demo dir, as in Makefile)
    'Drivers\CMSIS\Device\ST\STM32G4xx\system_stm32g4xx.c',
    'Drivers\STM32G4xx_HAL_Driver\Src\stm32g4xx_hal.c','Drivers\STM32G4xx_HAL_Driver\Src\stm32g4xx_hal_adc.c','Drivers\STM32G4xx_HAL_Driver\Src\stm32g4xx_hal_adc_ex.c','Drivers\STM32G4xx_HAL_Driver\Src\stm32g4xx_hal_cortex.c','Drivers\STM32G4xx_HAL_Driver\Src\stm32g4xx_hal_dma.c','Drivers\STM32G4xx_HAL_Driver\Src\stm32g4xx_hal_dma_ex.c','Drivers\STM32G4xx_HAL_Driver\Src\stm32g4xx_hal_flash.c','Drivers\STM32G4xx_HAL_Driver\Src\stm32g4xx_hal_flash_ex.c','Drivers\STM32G4xx_HAL_Driver\Src\stm32g4xx_hal_flash_ramfunc.c','Drivers\STM32G4xx_HAL_Driver\Src\stm32g4xx_hal_gpio.c','Drivers\STM32G4xx_HAL_Driver\Src\stm32g4xx_hal_pwr.c','Drivers\STM32G4xx_HAL_Driver\Src\stm32g4xx_hal_pwr_ex.c','Drivers\STM32G4xx_HAL_Driver\Src\stm32g4xx_hal_rcc.c','Drivers\STM32G4xx_HAL_Driver\Src\stm32g4xx_hal_rcc_ex.c','Drivers\STM32G4xx_HAL_Driver\Src\stm32g4xx_hal_tim.c','Drivers\STM32G4xx_HAL_Driver\Src\stm32g4xx_hal_tim_ex.c','Drivers\STM32G4xx_HAL_Driver\Src\stm32g4xx_hal_uart.c','Drivers\STM32G4xx_HAL_Driver\Src\stm32g4xx_hal_uart_ex.c','Drivers\STM32G4xx_HAL_Driver\Src\stm32g4xx_ll_adc.c','Drivers\STM32G4xx_HAL_Driver\Src\stm32g4xx_ll_gpio.c','Drivers\STM32G4xx_HAL_Driver\Src\stm32g4xx_ll_pwr.c','Drivers\STM32G4xx_HAL_Driver\Src\stm32g4xx_ll_utils.c')

$MaxFlash = 36864
$MaxRam   = 8192

# --- clean generated artifacts (mirror of `make clean`; only inside $Build) ---
if (-not $NoClean) {
    Write-Host "[build] cleaning generated artifacts in $Build"
    Get-ChildItem $Build -File | Where-Object { $_.Extension -in '.o','.d','.elf','.bin','.hex','.map' } | Remove-Item -Force
}

# --- compile (mirror of the `$(BUILD)/%.o: %.c` rule, cwd = demo dir) ---
Push-Location $Target
try {
    foreach ($src in $Sources) {
        $full = Join-Path $Target $src
        if (-not (Test-Path $full)) { throw "missing source: $full" }
        $stem = [System.IO.Path]::GetFileNameWithoutExtension($src)
        $obj  = Join-Path $Build "$stem.o"
        $dep  = Join-Path $Build "$stem.d"
        $depFwd = $dep -replace '\\','/'
        $args_ = $CFLAGS + @('-MMD','-MP',"-MF$depFwd",'-c', ($src -replace '\\','/'), '-o', ($obj -replace '\\','/'))
        & arm-none-eabi-gcc.exe @args_
        if ($LASTEXITCODE -ne 0) { throw "compile failed: $stem.c (exit $LASTEXITCODE)" }
    }

    # --- link (mirror of the `$(BUILD)/$(PROJECT).elf` rule) ---
    $objects = @($Sources | ForEach-Object { (Join-Path $Build ([System.IO.Path]::GetFileNameWithoutExtension($_) + '.o')) -replace '\\','/' })
    $elfFwd  = (Join-Path $Build 'efw_g431_cmd_demo.elf') -replace '\\','/'
    & arm-none-eabi-gcc.exe @LDFLAGS $objects -o $elfFwd
    if ($LASTEXITCODE -ne 0) { throw "link failed (exit $LASTEXITCODE)" }

    # --- bin + hex (mirror of objcopy rules) ---
    $bin = Join-Path $Build 'efw_g431_cmd_demo.bin'
    $hex = Join-Path $Build 'efw_g431_cmd_demo.hex'
    $elf = Join-Path $Build 'efw_g431_cmd_demo.elf'
    & arm-none-eabi-objcopy.exe -O binary $elf $bin; if ($LASTEXITCODE -ne 0) { throw 'objcopy bin failed' }
    & arm-none-eabi-objcopy.exe -O ihex   $elf $hex; if ($LASTEXITCODE -ne 0) { throw 'objcopy hex failed' }

    # --- size-check (mirror of the awk 'NR==2' logic) ---
    $sizeOut = & arm-none-eabi-size.exe $elf
    $row = @($sizeOut | Where-Object { $_.Trim() -ne '' }) | Select-Object -Last 1
    $f = @($row.Trim() -split '\s+'); $text = [int]$f[0]; $data = [int]$f[1]; $bss = [int]$f[2]
    $flashBytes = $text + $data
    $ramBytes = $data + $bss
    Write-Host "[build] size: text=$text data=$data bss=$bss"
    if ($flashBytes -gt $MaxFlash) { throw "size-check: Flash ${flashBytes} B exceeds ${MaxFlash} B" }
    if ($ramBytes -gt $MaxRam) { throw "size-check: RAM ${ramBytes} B exceeds ${MaxRam} B" }
    Write-Host "[build] size-check: Flash $flashBytes/$MaxFlash B, RAM $ramBytes/$MaxRam B"
} finally {
    Pop-Location
}

# --- sha256 vs protected manifest (read-only; mirrors `hash-check`) ---
Write-Host "[build] artifacts:"
$result = @{}
foreach ($art in @($elf, $bin, $hex)) {
    $h = (Get-FileHash -Algorithm SHA256 $art).Hash.ToLower()
    $result[[System.IO.Path]::GetFileName($art)] = $h
    Write-Host "  $h  $([System.IO.Path]::GetFileName($art))"
}

if (-not $NoHashCheck) {
    $manifest = Join-Path $Target 'release.sha256'
    Write-Host "[build] comparing against $manifest :"
    $allMatch = $true
    foreach ($line in (Get-Content -Encoding UTF8 $manifest)) {
        $t = $line.Trim()
        if (-not $t -or $t.StartsWith('#')) { continue }
        $parts = $t -split '\s+', 2
        $want = $parts[0].ToLower(); $name = [System.IO.Path]::GetFileName($parts[1].TrimStart('*'))
        $got = $result[$name]
        $ok = ($want -eq $got)
        if (-not $ok) { $allMatch = $false }
        Write-Host ("  {0,-9} {1}  (manifest {2})" -f $(if($ok){'MATCH'}else{'MISMATCH'}), $name, $want) | Out-Null
        Write-Host "    actual:   $got" | Out-Null
    }
    if ($allMatch) { Write-Host '[build] manifest: ALL MATCH' }
    else { Write-Host '[build] manifest: MISMATCH (release.sha256 was NOT modified)' }
}
Write-Host '[build] done (no flash performed)'
