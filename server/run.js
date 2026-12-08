// 通用 easyeda 调用器（参数经 node 传递，避免 PowerShell 把中文参数变成系统 ANSI 乱码）
// 用法: node run.js <easyeda args...>   → 输出写到 _run.json（UTF-8）
const fs = require('fs');
const { spawnSync } = require('child_process');

const args = process.argv.slice(2).map(a => (a.startsWith('@') ? fs.readFileSync(a.slice(1), 'utf8') : a));
if (!args.length) { console.log('用法: node run.js <easyeda args...>'); process.exit(0); }
const GLOBAL = ['--project', '新辅助电源板', '--doc', '856991b18342f31c'];
const r = spawnSync('easyeda', args.concat(GLOBAL), { encoding: 'utf8', maxBuffer: 64 * 1024 * 1024 });
let t = ((r.stdout || '') + (r.stderr || '')).replace(/^\uFEFF/, '').replace(/\u0000/g, '');
const s = t.indexOf('{'), e = t.lastIndexOf('}');
fs.writeFileSync('_run.json', s >= 0 && e > s ? t.slice(s, e + 1) : t, 'utf8');
console.log('ok=' + /"ok":\s*true/.test(t) + ' bytes=' + t.length);
console.log(t.length > 3000 ? t.slice(0, 3000) + '\n...(截断)' : t);
