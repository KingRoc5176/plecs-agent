// 取一次 sch list 并落盘为 UTF-8 的 _list.json（PowerShell 重定向会写成 UTF-16，破坏中文）
const fs = require('fs');
const { spawnSync } = require('child_process');
const GLOBAL = ['--project', '新辅助电源板', '--doc', '856991b18342f31c'];
const r = spawnSync('easyeda', ['sch', 'list', '--include-page-primitives', '--include-pins'].concat(GLOBAL),
  { shell: true, encoding: 'utf8', maxBuffer: 128 * 1024 * 1024 });
const t = ((r.stdout || '') + (r.stderr || '')).replace(/^\uFEFF/, '').replace(/\u0000/g, '');
const s = t.slice(t.indexOf('{'), t.lastIndexOf('}') + 1);
JSON.parse(s);                                  // 先自证是合法 JSON 再写盘
fs.writeFileSync('_list.json', s, 'utf8');
console.log('_list.json written, ' + s.length + ' chars');
