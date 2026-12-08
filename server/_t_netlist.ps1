$ErrorActionPreference = 'Stop'
$g = Get-Content .\_t_conn.json -Raw | ConvertFrom-Json
$netName = @{}
foreach ($n in $g.nets) { $netName[$n.id] = $n }
$pinPos = @{}
foreach ($c in $g.components) { foreach ($p in $c.pins) { $pinPos[($c.ref + '.' + $p.number)] = ($p.x.ToString() + ',' + $p.y.ToString()) } }
$groups = $g.connections | Group-Object netId
$o = @()
$o += ('TOTAL nets=' + $g.nets.Count + ' connections=' + $g.connections.Count)
foreach ($grp in $groups) {
    $nm = '?' + $grp.Name
    if ($netName.ContainsKey($grp.Name)) { $nm = $netName[$grp.Name].name + '/' + $netName[$grp.Name].role }
    $mem = @()
    foreach ($c in $grp.Group) {
        $ref = $c.componentId -replace '^cmp-', ''
        $key = $ref + '.' + $c.pinNumber
        $pp = ''
        if ($pinPos.ContainsKey($key)) { $pp = '@' + $pinPos[$key] }
        $mem += ($key + $pp)
    }
    $o += ($nm + ' [' + $grp.Count + '] :: ' + ($mem -join '  '))
}
$o += '--- ISSUES ---'
foreach ($i in $g.issues) { $o += ($i | ConvertTo-Json -Depth 5 -Compress) }
$o | Out-File -Encoding utf8 .\_t_netlist.txt
Write-Output 'ok'
