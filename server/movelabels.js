// 批量搬器件位号(Designator)文本：attribute-move 需要「完整原始记录」作为 expected
// 用法: node movelabels.js <partId>:<新X>:<新Y> [...]
const fs = require('fs');
const { spawnSync } = require('child_process');

const PROJECT_UUID = '898561abc3ebc03dbed350272e54a4035c5cdf370b6162f33f3f2f23e5a1d00f';
const DOC_UUID = '856991b18342f31c';
const GLOBAL = ['--project', '新辅助电源板', '--doc', DOC_UUID];

const t = fs.readFileSync('_list.json', 'utf8').replace(/^\uFEFF/, '').replace(/\u0000/g, '');
const j = JSON.parse(t.slice(t.indexOf('{'), t.lastIndexOf('}') + 1));
const pp = (j.result || j).pagePrimitives || {};
const attrs = pp.attributes || [];

const targets = process.argv.slice(2);
if (!targets.length) { console.log('用法: node movelabels.js <partId>:<newX>:<newY> ...'); process.exit(0); }

let bad = 0, done = 0;
for (const spec of targets) {
  // 写法：<partId>:<newX>:<newY>[:<fromX>:<fromY>]
  // fromX/fromY 用来覆盖 expected 里的旧坐标（daemon 的 list 快照可能滞后于刚做过的 attribute-move）
  const [pid, sx, sy, fx, fy] = spec.split(':');
  const nx = Number(sx), ny = Number(sy);
  const a = attrs.find(x => x.ParentPrimitiveId === pid && x.Key === 'Designator');
  if (!a) { console.log('FAIL 找不到 Designator 属性: ' + pid); bad++; continue; }
  const expect = Object.assign({}, a);           // 完整原始记录（含 primitiveId）
  if (fx !== undefined && fy !== undefined) { expect.X = Number(fx); expect.Y = Number(fy); }
  const move = {
    projectUuid: PROJECT_UUID,
    documentUuid: DOC_UUID,
    primitiveId: a.primitiveId,
    x: nx,
    y: ny,
    expected: expect,
  };
  fs.writeFileSync('_move.json', JSON.stringify(move, null, 1), 'utf8');
  const r = spawnSync('easyeda', ['sch', 'attribute-move', '--from', '_move.json'].concat(GLOBAL),
    { shell: true, encoding: 'utf8', maxBuffer: 16 * 1024 * 1024 });
  const out = ((r.stdout || '') + (r.stderr || '')).replace(/\u0000/g, '');
  const ok = /"ok":\s*true/.test(out);
  if (!ok) { console.log('FAIL ' + a.Value + ' (' + pid + ') :: ' + out.replace(/\s+/g, ' ').slice(0, 300)); bad++; }
  else { console.log('ok   ' + a.Value + ' (' + a.X + ',' + a.Y + ') -> (' + nx + ',' + ny + ')'); done++; }
}
console.log('\n== ' + done + ' moved, ' + bad + ' failed ==');
