$out = @()
$out += '=== Win32_SerialPort ==='
try {
  $s = Get-CimInstance Win32_SerialPort
  if ($s) { $s | ForEach-Object { $out += "  $($_.DeviceID) : $($_.Description)" } } else { $out += "  (none)" }
} catch { $out += "  ERR: $($_.Exception.Message)" }
$out += '=== USB registry VID filter ==='
try {
  $found = $false
  $usbKey = 'HKLM:\SYSTEM\CurrentControlSet\Enum\USB'
  Get-ChildItem $usbKey -ErrorAction SilentlyContinue | ForEach-Object {
    if ($_.PSChildName -match 'VID_0483|VID_1366|VID_3592|VID_0D28|VID_1FB9') { $found = $true; $out += "  $($_.PSChildName)" }
  }
  if (-not $found) { $out += "  (no matching USB VID found)" }
} catch { $out += "  ERR: $($_.Exception.Message)" }
$out += '=== Win32_PnPEntity (ST/Link/Debug/Serial/USB names) ==='
try {
  Get-CimInstance Win32_PnPEntity | Where-Object { $_.Name -match 'STLINK|ST-Link|STM32|DAP|J-Link|Serial|USB|Debug' } | ForEach-Object {
    $out += "  $($_.Name) | $($_.Status)"
  }
} catch { $out += "  ERR: $($_.Exception.Message)" }
$out | Out-File -FilePath 'D:\efw_studio\tools\_dsh_devscan2.out' -Encoding UTF8
Write-Output 'DONE'
