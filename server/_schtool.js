// _schtool.js —— 通过 easyeda.exe CLI 操作「新辅助电源板」原理图（数组参数，避开 PowerShell 引号问题）
// 用法：
//   node _schtool.js list <docUuid>                 列出元件：位号|primitiveId|器件名
//   node _schtool.js rename <docUuid> <json映射>     批量改位号，例：{"R_EN":"R1","C_IN1":"C1"}
//   node _schtool.js call <docUuid> <action> <json>
const { spawnSync } = require('child_process');

const EXE = 'C:\\Users\\21567\\.local\\bin\\easyeda.exe';
const PROJECT = '新辅助电源板';

function call(doc, action, payload) {
  const args = ['call', action, '--payload', JSON.stringify(payload || {}), '--project', PROJECT, '--doc', doc];
  const r = spawnSync(EXE, args, { encoding: 'utf8', maxBuffer: 256 * 1024 * 1024, shell: false });
  const out = (r.stdout || '') + (r.stderr || '');
  const start = out.indexOf('{');
  const end = out.lastIndexOf('}');
  if (start < 0 || end <= start) return { ok: false, raw: out.trim().slice(0, 800), status: r.status };
  try {
    return JSON.parse(out.slice(start, end + 1));
  } catch (e) {
    return { ok: false, raw: out.trim().slice(0, 800), parseError: String(e) };
  }
}

const cmd = process.argv[2] || 'list';
const doc = process.argv[3];

if (!doc) {
  console.log('usage: node _schtool.js <list|rename|call> <docUuid> ...');
  process.exit(1);
}

function shortName(c) {
  return (c.component && c.component.name) || c.name || '-';
}

if (cmd === 'list') {
  const r = call(doc, 'schematic.components.list', {});
  if (!r.ok) { console.log('ERR', JSON.stringify(r).slice(0, 700)); process.exit(1); }
  const cs = r.result.components || [];
  console.log('doc=' + doc, 'count=' + cs.length);
  const parts = cs.filter((c) => c.componentType === 'part');
  // 按 y 降序（上→下）、x 升序（左→右）排序，与图上阅读顺序一致
  parts.sort((a, b) => (b.y - a.y) || (a.x - b.x));
  for (const c of parts) {
    console.log([c.designator || '-', c.primitiveId, Math.round(c.x), Math.round(c.y), shortName(c)].join('|'));
  }
}

if (cmd === 'rename') {
  const map = JSON.parse(process.argv[4] || '{}');
  const r = call(doc, 'schematic.components.list', {});
  if (!r.ok) { console.log('ERR', JSON.stringify(r).slice(0, 700)); process.exit(1); }
  const cs = (r.result.components || []).filter((c) => c.componentType === 'part');
  const byDes = new Map(cs.map((c) => [c.designator, c]));
  let bad = 0;
  for (const oldDes of Object.keys(map)) {
    if (!byDes.has(oldDes)) { console.log('MISSING', oldDes); bad++; }
  }
  if (bad) { console.log('abort: ' + bad + ' designator(s) not found, nothing written'); process.exit(2); }

  let done = 0, failed = 0;
  for (const oldDes of Object.keys(map)) {
    const c = byDes.get(oldDes);
    const res = call(doc, 'schematic.component.modify', { primitiveId: c.primitiveId, patch: { designator: map[oldDes] } });
    const st = res.result || {};
    const ok = res.ok && !res.error && !st.partial;
    if (ok) done++; else failed++;
    console.log(`${ok ? 'OK ' : 'ERR'} ${oldDes} -> ${map[oldDes]} applied=${JSON.stringify(st.applied || null)} notApplied=${JSON.stringify(st.notApplied || null)}`);
    if (!ok) console.log('   ' + JSON.stringify(res.error || res.raw || st).slice(0, 300));
  }
  console.log('done=' + done, 'failed=' + failed);
}

if (cmd === 'pclist') {
  const r = call(doc, 'pcb.components.list', {});
  if (!r.ok) { console.log('ERR', JSON.stringify(r).slice(0, 700)); process.exit(1); }
  const cs = r.result.components || [];
  console.log('pcb=' + doc, 'count=' + cs.length);
  for (const c of cs) console.log([c.designator || '-', c.primitiveId, Math.round(c.x), Math.round(c.y)].join('|'));
}

if (cmd === 'annotate') {
  // 两阶段重编号：{ primitiveId: 目标位号 }
  // 先全部改成临时唯一名 ZZn，再改成目标名，避免 C1→C5 / C7→C1 这类交换冲突
  const rawArg = process.argv[4] || '{}';
  const map = rawArg.trim().startsWith('{') ? JSON.parse(rawArg) : JSON.parse(require('fs').readFileSync(rawArg, 'utf8'));
  const ids = Object.keys(map);
  if (!ids.length) { console.log('empty map'); process.exit(1); }

  const r0 = call(doc, 'schematic.components.list', {});
  if (!r0.ok) { console.log('ERR list', JSON.stringify(r0).slice(0, 600)); process.exit(1); }
  const parts = (r0.result.components || []).filter((c) => c.componentType === 'part');
  const byId = new Map(parts.map((c) => [c.primitiveId, c]));
  const missing = ids.filter((id) => !byId.has(id));
  if (missing.length) { console.log('MISSING ids: ' + missing.join(',')); process.exit(2); }
  const targets = Object.values(map);
  const dup = targets.filter((t, i) => targets.indexOf(t) !== i);
  if (dup.length) { console.log('DUPLICATE targets: ' + dup.join(',')); process.exit(2); }

  const before = ids.map((id) => `${byId.get(id).designator} -> ${map[id]}`);
  console.log('plan (' + ids.length + '):');
  for (const b of before) console.log('  ' + b);

  let fail = 0;
  // 阶段 1：临时名
  for (let i = 0; i < ids.length; i++) {
    const tmp = 'ZZ' + String(i + 1).padStart(3, '0');
    const res = call(doc, 'schematic.component.modify', { primitiveId: ids[i], patch: { designator: tmp } });
    const st = res.result || {};
    if (!(res.ok && !res.error && !st.partial)) { fail++; console.log('ERR(t1) ' + ids[i] + ' -> ' + tmp + ' ' + JSON.stringify(res.error || st).slice(0, 200)); }
  }
  console.log('phase1 fail=' + fail);

  // 阶段 2：目标名
  let fail2 = 0;
  for (const id of ids) {
    const res = call(doc, 'schematic.component.modify', { primitiveId: id, patch: { designator: map[id] } });
    const st = res.result || {};
    if (!(res.ok && !res.error && !st.partial)) { fail2++; console.log('ERR(t2) ' + id + ' -> ' + map[id] + ' ' + JSON.stringify(res.error || st).slice(0, 200)); }
  }
  console.log('phase2 fail=' + fail2);

  // 回读验证
  const r1 = call(doc, 'schematic.components.list', {});
  const after = new Map(((r1.result || {}).components || []).filter((c) => c.componentType === 'part').map((c) => [c.primitiveId, c.designator]));
  let mismatch = 0;
  for (const id of ids) {
    if (after.get(id) !== map[id]) { mismatch++; console.log('MISMATCH ' + id + ' expected=' + map[id] + ' actual=' + after.get(id)); }
  }
  console.log('verify mismatch=' + mismatch);
  const all = [...after.values()];
  const dups = all.filter((d, i) => all.indexOf(d) !== i);
  console.log('designator count=' + all.length + ' duplicates=' + (dups.length ? dups.join(',') : 'none'));
}

if (cmd === 'call') {
  const action = process.argv[4];
  let payload = {};
  if (process.argv[5]) { try { payload = JSON.parse(process.argv[5]); } catch (e) { console.log('bad json'); process.exit(1); } }
  const r = call(doc, action, payload);
  console.log(JSON.stringify(r).slice(0, 3000));
}
