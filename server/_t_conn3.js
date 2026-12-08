const fs=require('fs');
let raw=fs.readFileSync('_t_conn3.json','utf8');
if(raw.charCodeAt(0)===0xFEFF) raw=raw.slice(1);
const j=JSON.parse(raw);
const nets=j.nets||[];
const conns=j.connections||[];
const byNet={};
for(const c of conns){
  const ref=(c.componentId||'').replace(/^cmp-/,'');
  (byNet[c.netId]=byNet[c.netId]||[]).push(ref+':'+c.pinNumber);
}
const rows=nets.map(n=>({name:n.name||'(unnamed)',role:n.role||'',pts:byNet[n.id]||[]}));
rows.sort((a,b)=>b.pts.length-a.pts.length);
console.log('nets:',rows.length,'points:',conns.length);
for(const n of rows) console.log(String(n.pts.length).padStart(2),n.name.padEnd(10),n.role.padEnd(8),n.pts.join(' '));
const singles=rows.filter(n=>n.pts.length<=1);
console.log('single-end nets:',singles.length, singles.map(s=>s.name).join(','));
