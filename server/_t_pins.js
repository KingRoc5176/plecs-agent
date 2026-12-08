const fs = require('fs');
function load(p){ let r = fs.readFileSync(p,'utf8'); if(r.charCodeAt(0)===0xFEFF) r=r.slice(1); return JSON.parse(r); }
const j = load(process.argv[3] || '_t_geo5.json');
const g = j.result || j;
const parts = g.parts || g.components;
const want = process.argv[2] || 'L1';
const p = parts.find(q => q.designator === want);
if (!p) { console.log('not found; have:', parts.map(q=>q.designator).join(',')); process.exit(1); }
p.pins.forEach(q => console.log('pin', q.pinNumber, q.pinName, 'x', q.x, 'y', q.y, 'rot', q.rotation, 'nc', q.noConnected, 'net', q.net));
console.log('bbox', JSON.stringify(p.bbox));
