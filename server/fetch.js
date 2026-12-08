// 通用 easyeda 调用器：spawnSync 直接拿 stdout（避免 PowerShell 重定向写出 UTF-16），统一转成 UTF-8
// 用法: node fetch.js <outFile> <easyeda args...>
const fs = require('fs');
const { spawnSync } = require('child_process');

const [outFile, ...args] = process.argv.slice(2);
if (!outFile || !args.length) { console.log('用法: node fetch.js <outFile> <easyeda args...>'); process.exit(0); }

const GLOBAL = ['--project', '新辅助电源板', '--doc', '856991b18342f31c'];
const r = spawnSync('easyeda', args.concat(GLOBAL), { shell: true, encoding: 'utf8', maxBuffer: 64 * 1024 * 1024 });
let t = ((r.stdout || '') + (r.stderr || '')).replace(/^\uFEFF/, '').replace(/\u0000/g, '');
const s = t.indexOf('{'), e = t.lastIndexOf('}');
fs.writeFileSync(outFile, s >= 0 && e > s ? t.slice(s, e + 1) : t, 'utf8');
const ok = /"ok":\s*true/.test(t);
console.log(outFile + ' written (' + t.length + ' chars, ok=' + ok + ')');
