$Root = Split-Path -Parent $PSScriptRoot
foreach ($file in @('.vimas-frontend.pid','.vimas-backend.pid')) {
  $path = Join-Path $Root $file
  if (Test-Path $path) { $id = [int](Get-Content $path); & taskkill.exe /PID $id /T /F 2>$null | Out-Null; Remove-Item $path -Force }
}
Write-Host 'VIMAS launcher processes stopped.'
