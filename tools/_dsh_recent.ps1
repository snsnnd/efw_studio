$ErrorActionPreference = "SilentlyContinue"
$cutoff = (Get-Date).AddMinutes(-40)
Get-ChildItem D:\efw_studio -Recurse -File -Depth 4 |
  Where-Object { $_.LastWriteTime -gt $cutoff -and $_.FullName -notmatch "\\node_modules\\|\\.venv(-win)?\\|\\.tools\\|\\.git\\|build-" } |
  Sort-Object LastWriteTime -Descending | Select-Object -First 25 LastWriteTime, FullName |
  Format-Table -AutoSize | Out-String -Width 250
