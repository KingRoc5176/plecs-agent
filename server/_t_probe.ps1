$ErrorActionPreference = 'Stop'
$g = Get-Content .\_t_conn.json -Raw | ConvertFrom-Json
$o = @()
foreach ($p in $g.PSObject.Properties) {
    $v = $p.Value
    if ($v -is [System.Array]) {
        $o += ($p.Name + ' : array ' + $v.Count)
    } else {
        $o += ($p.Name + ' : ' + ($v | ConvertTo-Json -Compress -Depth 2))
    }
}
$o += '--- FIRST COMPONENT ---'
$o += ($g.components[0] | ConvertTo-Json -Depth 6 -Compress)
$o += '--- FIRST NET ---'
$o += ($g.nets[0] | ConvertTo-Json -Depth 6 -Compress)
$o += '--- FIRST CONNECTION ---'
$o += ($g.connections[0] | ConvertTo-Json -Depth 6 -Compress)
$o | Out-File -Encoding utf8 .\_t_readkeys.txt
Write-Output 'ok'
