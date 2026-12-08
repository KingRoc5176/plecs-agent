$ErrorActionPreference = 'Stop'
$exe = 'C:\Users\21567\.local\bin\easyeda.exe'
$psi = New-Object System.Diagnostics.ProcessStartInfo
$psi.FileName = $exe
$psi.Arguments = '--project "新辅助电源板" --doc "856991b18342f31c" call schematic.components.list --payload "{\"includePins\":true,\"includePinNets\":true}" --window "43f3fb9a-59b6-4333-8859-14e2e348ea2a"'
$psi.UseShellExecute = $false
$psi.RedirectStandardOutput = $true
$psi.RedirectStandardError = $true
$psi.StandardOutputEncoding = [System.Text.Encoding]::UTF8
$psi.StandardErrorEncoding = [System.Text.Encoding]::UTF8
$p = [System.Diagnostics.Process]::Start($psi)
$outStr = $p.StandardOutput.ReadToEnd()
$errStr = $p.StandardError.ReadToEnd()
$p.WaitForExit()
$lines = New-Object System.Collections.Generic.List[string]
if ($errStr) { $lines.Add('STDERR: ' + $errStr) }
try { $j = $outStr | ConvertFrom-Json } catch { $lines.Add('PARSE FAIL: ' + $outStr.Substring(0, [Math]::Min(400, $outStr.Length))); $lines | Out-File -Encoding utf8 _tmp_pins.txt; exit 0 }
if (-not $j.ok) { $lines.Add('NOT OK: ' + $outStr.Substring(0, [Math]::Min(400, $outStr.Length))); $lines | Out-File -Encoding utf8 _tmp_pins.txt; exit 0 }
foreach ($c in $j.result.components) {
  if (-not $c.designator) { continue }
  $lines.Add(('{0} | {1} | rot={2} | x={3} y={4} | {5}' -f $c.designator, $c.name, $c.rotation, $c.x, $c.y, $c.componentType))
  foreach ($pin in $c.pins) {
    $lines.Add(('    p{0} x={1} y={2} rot={3} net={4} nc={5}' -f $pin.pinNumber, $pin.x, $pin.y, $pin.rotation, $pin.net, $pin.noConnected))
  }
}
$lines | Out-File -Encoding utf8 _tmp_pins.txt
'done ' + $lines.Count
