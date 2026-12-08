$ErrorActionPreference = 'Stop'
$exe = 'C:\Users\21567\.local\bin\easyeda.exe'
$payload = '{\"includePins\":true,\"includePinNets\":true}'
$raw = & $exe --project '新辅助电源板' --doc '856991b18342f31c' call schematic.components.list --payload $payload --window '43f3fb9a-59b6-4333-8859-14e2e348ea2a'
$j = ($raw -join "`n") | ConvertFrom-Json
if (-not $j.ok) { 'ERROR: ' + ($j | ConvertTo-Json -Depth 5 -Compress) | Out-File -Encoding utf8 _tmp_u1pins.json; exit 0 }
$u = $j.result.components | Where-Object { $_.designator -eq 'U1' }
$lines = @()
$lines += 'components: ' + (($j.result.components | ForEach-Object { $_.designator } | Sort-Object) -join ',')
$lines += 'U1 keys: ' + (($u.PSObject.Properties.Name) -join ',')
$lines += 'U1 pinCount: ' + $u.pins.Count
foreach ($p in $u.pins) {
  $lines += ($p | ConvertTo-Json -Depth 3 -Compress)
}
$lines | Out-File -Encoding utf8 _tmp_u1pins.json
'written'
