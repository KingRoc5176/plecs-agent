// 从 sch check 报告里抽出「重复 netflag」中建议删除的 id，单独删除并逐条核对
const fs = require('fs');
const { spawnSync } = require('child_process');

const WIN = '29cef377-137d-434a-939f-a3f3ffefd742';
const DOC = '856991b18342f31c';
const GLOBAL = ['--project', '新辅助电源板', '--doc', DOC];

const text = fs.readFileSync(process.argv[2] || '_chk.json', 'utf8').replace(/\u0000/g, '');
const ids = [];
for (const line of text.split(/\r?\n/)) {
  if (!line.includes('duplicate-net-marker')) continue;
  const m = line.match(/删除\s+([0-9a-f]{16})/);
  if (m && !ids.includes(m[1])) ids.push(m[1]);
}
console.log('delete candidates: ' + ids.length);

let bad = 0;
for (const id of ids) {
  const r = spawnSync('easyeda', ['sch', 'prim-delete', '--ids', id].concat(GLOBAL),
    { shell: true, encoding: 'utf8' });
  const out = (r.stdout || '') + (r.stderr || '');
  const ok = /"ok":\s*true/.test(out);
  if (!ok) { bad++; console.log('FAIL ' + id + ' :: ' + out.replace(/\s+/g, ' ').slice(0, 200)); }
  else console.log('ok   ' + id);
}
console.log('== ' + ids.length + ' deletes, ' + bad + ' failures ==');
