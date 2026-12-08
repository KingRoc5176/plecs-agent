// 搬移「图纸(sheet)级」属性文本的坐标：Name / Description / Drawed
// attribute-move 需要 ownerType:"sheet" + 完整原始记录作为 expected
// 用法: node movesheet.js <list.json> <Key>:<newX>:<newY> [...]
const fs = require('fs');
const { spawnSync } = require('child_process');

const PROJECT_UUID = '898561abc3ebc03dbed350272e54a4035c5cdf370b6162f33f3f2f23e5a1d00f';
const DOC_UUID = '856991b18342f31c';
const SHEET_ID = '0758d4bf6412b30c';
const GLOBAL = ['--project', '新辅助电源板', '--doc', DOC_UUID];

const src = process.argv[2];
const targets = process.argv.slice(3);
if (!src || !targets.length) { console.log('用法: node movesheet.js <list.json> <Key>:<newX>:<newY> ...'); process.exit(0); }

const t = fs.readFileSync(src, 'utf8').replace(/^\uFEFF/, '').replace(/\u0000/g, '');
const j = JSON.parse(t.slice(t.indexOf('{'), t.lastIndexOf('}') + 1));
const attrs = (((j.result || j).pagePrimitives) || {}).attributes || [];

let bad = 0, done = 0;
for (const spec of targets) {
  const [key, sx, sy] = spec.split(':');
  const nx = Number(sx), ny = Number(sy);
  if (!key || !Number.isFinite(nx) || !Number.isFinite(ny)) { console.log('FAIL 写法错误: ' + spec); bad++; continue; }
  const a = attrs.find(x => x.ParentPrimitiveId === SHEET_ID && x.Key === key);
  if (!a) { console.log('FAIL 图纸属性不存在: ' + key); bad++; continue; }
  const expect = Object.assign({}, a);            // 完整原始记录（含 primitiveId / Value / ValueVisible）
  const move = {
    projectUuid: PROJECT_UUID,
    documentUuid: DOC_UUID,
    ownerType: 'sheet',
    primitiveId: a.primitiveId,
    x: nx,
    y: ny,
    expected: expect,
  };
  const f = '_movesheet_' + key.replace(/\W+/g, '_') + '.json';
  fs.writeFileSync(f, JSON.stringify(move, null, 1), 'utf8');
  const r = spawnSync('easyeda', ['sch', 'attribute-move', '--from', f].concat(GLOBAL),
    { encoding: 'utf8', maxBuffer: 16 * 1024 * 1024 });
  const out = (((r.stdout || '') + (r.stderr || '')).replace(/^\uFEFF/, '').replace(/\u0000/g, ''))
    .replace(/^.*?WindowsPowerShell[^\n]*\n/gmi, '').trim();
  if (!/"ok":\s*true/.test(out)) { console.log('FAIL ' + key + ' :: ' + out.replace(/\s+/g, ' ').slice(0, 400)); bad++; }
  else { console.log('ok   ' + key + ' (' + a.X + ',' + a.Y + ') -> (' + nx + ',' + ny + ')'); done++; }
}
console.log('\n== ' + done + ' moved, ' + bad + ' failed ==');
