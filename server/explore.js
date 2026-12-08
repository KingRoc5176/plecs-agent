const fs = require('fs');
const t = fs.readFileSync(process.argv[2] || '_list.json', 'utf8').replace(/^\uFEFF/, '').replace(/\u0000/g, '');
const j = JSON.parse(t.slice(t.indexOf('{'), t.lastIndexOf('}') + 1));
const res = j.result || j;
for (const k of Object.keys(res)) {
  const v = res[k];
  console.log(k, Array.isArray(v) ? 'array n=' + v.length : typeof v);
}
console.log('--- res.wires:', JSON.stringify(res.wires).slice(0, 500));
console.log('--- res.components[0]:', JSON.stringify(res.components[0]).slice(0, 700));
console.log('--- pp.wires[0]:', JSON.stringify(res.pagePrimitives.wires[0]).slice(0, 500));
console.log('--- pp.pins[0]:', JSON.stringify(res.pagePrimitives.pins[0]).slice(0, 300));
const at = res.pagePrimitives.attributes.filter(a => a.Key === 'Name' || a.Key === 'Net');
console.log('--- attrs Name/Net n=' + at.length, JSON.stringify(at.slice(0, 4)));
