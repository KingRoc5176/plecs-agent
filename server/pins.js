// 打印 connectivity 快照里每个器件的引脚绝对坐标
const fs = require('fs');
const t = fs.readFileSync(process.argv[2], 'utf8').replace(/^\uFEFF/, '').replace(/\u0000/g, '');
const j = JSON.parse(t.slice(t.indexOf('{')));
const only = process.argv[3];
for (const c of (j.components || [])) {
  if (only && c.ref !== only) continue;
  const pins = (c.pins || []).map(function (p) { return p.number + '@' + p.x + ',' + p.y; });
  console.log(c.ref + ' pins=' + pins.length + ' :: ' + pins.join(' '));
}
