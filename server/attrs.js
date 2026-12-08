// 打印指定 bbox 内所有 attributes（含 Key/Value/X/Y），用于判断标号撞的是不是器件文本
const fs = require('fs');
const [x0, y0, x1, y1] = (process.argv[3] || '-1e9,-1e9,1e9,1e9').split(',').map(Number);
const t = fs.readFileSync(process.argv[2] || '_list.json', 'utf8').replace(/^\uFEFF/, '').replace(/\u0000/g, '');
const j = JSON.parse(t.slice(t.indexOf('{'), t.lastIndexOf('}') + 1));
const res = j.result || j;
const pp = res.pagePrimitives || {};
const ids = (process.argv[4] || '').split(',').filter(Boolean);
const compName = {};
for (const c of (pp.components || [])) compName[c.primitiveId] = c.componentType || '';
for (const a of (pp.attributes || [])) {
  if (!a.ParentPrimitiveId) continue;
  if (ids.length && !ids.includes(a.ParentPrimitiveId)) continue;
  const inBox = a.X >= x0 && a.X <= x1 && a.Y >= y0 && a.Y <= y1;
  if (!ids.length && !inBox) continue;
  if (!a.Value && a.Key !== 'Value') continue;
  console.log('ATTR ' + a.ParentPrimitiveId + '(' + (compName[a.ParentPrimitiveId] || '?') + ') ' + a.Key +
    '="' + a.Value + '" @' + a.X + ',' + a.Y + ' r' + (a.Rotation || 0));
}
