// 在 _chk.json（--json 版）里找 marker-overlap 的真实矩形；并列出指定 bbox 内器件的位号矩形
const fs = require('fs');
function load(p) {
  const t = fs.readFileSync(p, 'utf8').replace(/^\uFEFF/, '').replace(/\u0000/g, '');
  const j = JSON.parse(t.slice(t.indexOf('{'), t.lastIndexOf('}') + 1));
  return j.result || j;
}
const chk = load('_chk.json');
console.log('check keys:', Object.keys(chk));
const f = (chk.findings || []);
console.log('findings n=' + f.length);
console.log('sample:', JSON.stringify(f[0]));
for (const x of f) console.log(JSON.stringify(x));


const des = load('_des.json');
const list = des.designators || des;
const [x0, y0, x1, y1] = (process.argv[2] || '-1e9,-1e9,1e9,1e9').split(',').map(Number);
console.log('--- designators in box ---');
for (const d of list) {
  const b = d.bbox || {};
  if (b.maxX < x0 || b.minX > x1 || b.maxY < y0 || b.minY > y1) continue;
  console.log(d.value + '  x[' + b.minX + ',' + b.maxX + '] y[' + b.minY + ',' + b.maxY + ']');
}
