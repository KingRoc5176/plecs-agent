const fs = require('fs');
function load(p){ let r = fs.readFileSync(p,'utf8'); if(r.charCodeAt(0)===0xFEFF) r=r.slice(1); return JSON.parse(r); }
const j = load('_t_conn.json'); const c = j.result || j;
const byId = {}; (c.components||[]).forEach(x => byId[x.id||x.componentId] = x);
const netById = {}; (c.nets||[]).forEach(n => netById[n.id] = n.name);
const map = {};
(c.connections||[]).forEach(k => {
  const name = netById[k.netId] || '?';
  const comp = byId[k.componentId] || {};
  const des = comp.designator || comp.name || k.componentId;
  (map[name] = map[name] || []).push(des + ':' + k.pinNumber);
});
Object.keys(map).sort().forEach(n => console.log(n.padEnd(9), map[n].join(' ')));
if (process.argv[2]) { const w = process.argv[2]; console.log('\n-- net of ' + w + ':', Object.keys(map).filter(n => map[n].some(m => m.startsWith(w + ':'))).join(',')); }
