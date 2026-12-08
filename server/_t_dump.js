// dump geometry: U1 pin table by side + all parts
const fs = require('fs');
let raw = fs.readFileSync(process.argv[2] || '_t_geoB.json', 'utf8');
if (raw.charCodeAt(0) === 0xFEFF) raw = raw.slice(1);
const i = raw.indexOf('{', raw.search(/\{/));
const g = JSON.parse(raw.slice(raw.search(/^\s*\{/m) >= 0 ? raw.search(/^\s*\{/m) : i)).result || {};
const parts = g.parts || g.components || [];
const wires = g.wires || [];

const u1 = parts.find(p => p.designator === 'U1');
if (u1) {
  const b = u1.bbox;
  console.log('U1 body bbox', JSON.stringify(b), 'center', u1.x, u1.y, 'pins', u1.pins.length);
  const cx = (b.minX + b.maxX) / 2, cy = (b.minY + b.maxY) / 2;
  const sides = { L: [], R: [], T: [], B: [], IN: [] };
  for (const p of u1.pins) {
    let s;
    if (p.x < b.minX - 1) s = 'L';
    else if (p.x > b.maxX + 1) s = 'R';
    else if (p.y > b.maxY + 1) s = 'T';
    else if (p.y < b.minY - 1) s = 'B';
    else s = 'IN';
    sides[s].push(p);
  }
  for (const s of ['L', 'R', 'T', 'B', 'IN']) {
    if (!sides[s].length) continue;
    sides[s].sort((a, b2) => (s === 'T' || s === 'B') ? a.x - b2.x : b2.y - a.y);
    console.log('\n--- side', s, '---');
    for (const p of sides[s]) console.log(`  ${String(p.pinNumber).padStart(3)} ${String(p.name || p.pinName || '').padEnd(9)} @ ${p.x},${p.y}`);
  }
}
console.log('\n--- other parts ---');
for (const p of parts) {
  if (p.designator === 'U1') continue;
  const b = p.bbox || {};
  console.log(`${p.designator.padEnd(9)} id=${p.id || p.primitiveId || p.uniqueId} @ ${p.x},${p.y} bbox[${b.minX},${b.minY}->${b.maxX},${b.maxY}] rot=${p.rotation} ` +
    (p.pins || []).map(q => `${q.pinNumber}@${q.x},${q.y}`).join(' '));
}
console.log('\n--- wires:', wires.length, '---');
