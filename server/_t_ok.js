const { spawnSync } = require('child_process');
const args = process.argv.slice(2);
const r = spawnSync('easyeda', args, { shell: true, encoding: 'utf8' });
const out = (r.stdout || '') + (r.stderr || '');
const s = out.indexOf('{');
let j = null;
try { j = JSON.parse(out.slice(s)); } catch (e) { }
if (!j) { console.log('RAW:', out.slice(0, 800)); process.exit(1); }
console.log('ok=' + j.ok);
if (j.error) console.log('error=' + j.error.code + ' :: ' + String(j.error.message).slice(0, 600));
const res = j.result || {};
const keys = Object.keys(res);
const brief = {};
for (const k of keys) {
  const v = res[k];
  if (Array.isArray(v)) brief[k] = 'array(' + v.length + ')';
  else if (v && typeof v === 'object') brief[k] = 'object';
  else brief[k] = v;
}
console.log('result=' + JSON.stringify(brief).slice(0, 900));
