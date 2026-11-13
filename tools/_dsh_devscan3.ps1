$out = @()
$out += '=== Full USB instance ids (0483 / 0D28) ==='
Get-ChildItem 'HKLM:\SYSTEM\CurrentControlSet\Enum\USB' -ErrorAction SilentlyContinue | ForEach-Object {
  if ($_.PSChildName -match 'VID_0483|VID_0D28') {
    $out += '  ' + $_.PSChildName
    Get-ChildItem $_.PSPath -ErrorAction SilentlyContinue | ForEach-Object { $out += '    ' + $_.PSChildName }
  }
}
$out += '=== Driver / interface details for 0D28 composite ==='
try {
  Get-CimInstance Win32_PnPEntity | Where-Object { $_.PnPDeviceID -match '0D28' } | ForEach-Object {
    $out += "  $($_.PnPDeviceID) | $($_.Name) | $($_.Status)"
  }
  Get-CimInstance Win32_PnPEntity | Where-Object { $_.PnPDeviceID -match '0483' } | ForEach-Object {
    $out += "  $($_.PnPDeviceID) | $($_.Name) | $($_.Status)"
  }
} catch { $out += "  ERR: $($_.Exception.Message)" }
$out += '=== COM ports (recheck) ==='
try {
  $s = Get-CimInstance Win32_SerialPort
  if ($s) { $s | ForEach-Object { $out += "  $($_.DeviceID) : $($_.Description)" } } else { $out += '  (none)' }
} catch { $out += "  ERR: $($_.Exception.Message)" }
$out | Out-File -FilePath 'D:\efw_studio\tools\_dsh_devscan3.out' -Encoding UTF8
Write-Output 'DONE'
