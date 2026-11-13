# 枚举串口与调试器设备（DSH 团队用，临时脚本）
$ErrorActionPreference = 'SilentlyContinue'
Write-Output '=== PnP devices (serial/debug related) ==='
Get-PnpDevice -PresentOnly |
  Where-Object {
    $_.FriendlyName -match 'COM|STLINK|ST-Link|STM32|DAP|J-Link|CMSIS|probe|Debug' -or
    $_.InstanceId -match 'VID_0483|VID_1366|VID_3592|VID_0D28'
  } |
  Select-Object Status, Class, FriendlyName, InstanceId |
  Format-Table -AutoSize | Out-String -Width 220

Write-Output '=== Win32_SerialPort (COM ids) ==='
Get-CimInstance Win32_SerialPort | Select-Object DeviceID, Description |
  Format-Table -AutoSize | Out-String -Width 220

Write-Output '=== USB devices ==='
Get-CimInstance Win32_USBControllerDevice | ForEach-Object {
  $d = Get-CimInstance Win32_PnPEntity -Filter "DeviceID = '$($_.DeviceID)'"
  "$($_.DeviceID) | $($_.Description) | $($d.Name)"
}
