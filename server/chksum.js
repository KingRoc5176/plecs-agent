// 汇总 _chk*.json：按 type 分组 + summary 原文
const fs = require('fs');
const p = process.argv[2] || '_chk2.json';
const t = fs.readFileSync(p, 'utf8').replace(/^\uFEFF/, '').replace(/\u0000/g, '');
const j = JSON.parse(t.slice(t.indexOf('{'), t.lastIndexOf('}') + 1));
const res = j.result || j;
console.log('passed=' + res.passed);
console.log('summary=' + JSON.stringify(res.summary));
const f = res.findings || [];
const by = {};
for (const x of f) (by[x.type] = by[x.type] || []).push(x);
console.log('findings n=' + f.length);
for (const k of Object.keys(by).sort()) console.log('  ' + k + ' x' + by[k].length);
if (process.argv[3] === '-v') {
  for (const k of Object.keys(by).sort()) {
    console.log('== ' + k);
    for (const x of by[k]) {
      const b = x.bbox || {};
      console.log('   ' + (x.primitiveId || '') + ' ' + (x.message || '').replace(/\s+/g, ' ').slice(0, 150) +
        '  [' + b.minX + '..' + b.maxX + ' , ' + b.minY + '..' + b.maxY + ']');
    }
  }
}
