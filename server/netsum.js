// 读取 connectivity 快照，打印 <net> <= 端子列表
const fs = require('fs');
const file = process.argv[2];
let t = fs.readFileSync(file, 'utf8').replace(/^\uFEFF/, '').replace(/\u0000/g, '');
const j = JSON.parse(t.slice(t.indexOf('{')));
const comps = j.components || [];
const nets = j.nets || [];
const conns = j.connections || [];
const refById = {};
for (const c of comps) refById[c.id] = c.ref || c.id;
const netName = {};
for (const n of nets) netName[n.id] = n.name;
const members = {};
for (const c of conns) {
  const term = (refById[c.componentId] || c.componentId) + ':' + c.pinNumber;
  (members[c.netId] = members[c.netId] || []).push(term);
}
const lines = [];
for (const id of Object.keys(members)) {
  const name = netName[id] || id;
  lines.push(name + ' <= ' + members[id].sort().join(' '));
}
lines.sort();
console.log(lines.join('\n'));
console.log('---- components: ' + comps.length + ', netsWithPins: ' + lines.length);
// 未出现在任何网络里的脚
const all = {};
for (const c of comps) for (const p of (c.pins || [])) (all[c.ref] = all[c.ref] || []).push(p.number);
const used = {};
for (const c of conns) (used[refById[c.componentId]] = used[refById[c.componentId]] || {})[c.pinNumber] = 1;
const floating = [];
for (const ref of Object.keys(all)) for (const pn of all[ref]) if (!used[ref] || !used[ref][pn]) floating.push(ref + ':' + pn);
console.log('no-net pins: ' + floating.sort().join(' '));
