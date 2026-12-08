// 按 bbox 打印页面图元（器件 / 导线 / 标号），用于精确规划微调
const fs = require('fs');
const { spawnSync } = require('child_process');
const GLOBAL = ['--project', '新辅助电源板', '--doc', '856991b18342f31c'];

const file = process.argv[2];
const [x0, y0, x1, y1] = (process.argv[3] || '-1e9,-1e9,1e9,1e9').split(',').map(Number);

let t;
if (file && file !== 'null' && file !== '-') t = fs.readFileSync(file, 'utf8');
else {
  const r = spawnSync('easyeda', ['sch', 'list', '--include-page-primitives', '--include-pins'].concat(GLOBAL),
    { shell: true, encoding: 'utf8', maxBuffer: 64 * 1024 * 1024 });
  t = (r.stdout || '') + (r.stderr || '');
}
t = t.replace(/^\uFEFF/, '').replace(/\u0000/g, '');
const j = JSON.parse(t.slice(t.indexOf('{'), t.lastIndexOf('}') + 1));
const res = j.result || j;
const pp = res.pagePrimitives || {};
const hit = (x, y) => x >= x0 && x <= x1 && y >= y0 && y <= y1;

// pagePrimitives.components 是精简版（无坐标），坐标在同名 attributes(Key=Name) 上
const comps = (pp.components || []);
const attrs = (pp.attributes || []);

for (const c of comps) {
  const at = attrs.find(a => a.ParentPrimitiveId === c.primitiveId && a.Key === 'Name');
  if (!at) continue;
  const type = c.componentType || '';
  if (type === 'sheet') continue;                     // 图框跳过
  if (!hit(at.X, at.Y)) continue;
  console.log('COMP ' + c.primitiveId + ' ' + type + ' name=' + (at.Value || '') +
    ' @' + at.X + ',' + at.Y + ' r' + (c.rotation || 0));
}
for (const w of (pp.wires || [])) {
  const L = w.Line || [];
  if (!hit(L[0], L[1]) && !hit(L[2], L[3])) continue;
  console.log('WIRE ' + w.primitiveId + ' net=' + (w.Net || '') + ' :: ' + L.join(','));
}
