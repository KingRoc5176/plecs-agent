// _pcbtool.js —— 通过 easyeda.exe CLI 调用 PCB 动作（数组参数，避开 PowerShell 引号问题）
const { spawnSync } = require('child_process');

const EXE = 'C:\\Users\\21567\\.local\\bin\\easyeda.exe';
const PROJECT = '新辅助电源板';
const DOC = 'PCB1';

function call(action, payload, extraArgs) {
  const args = ['call', action, '--payload', JSON.stringify(payload || {})];
  if (extraArgs) args.push(...extraArgs);
  args.push('--project', PROJECT, '--doc', DOC);
  const r = spawnSync(EXE, args, { encoding: 'utf8', maxBuffer: 64 * 1024 * 1024, shell: false });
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

if (cmd === 'list') {
  const r = call('pcb.components.list', {});
  if (!r.ok) { console.log('ERR', JSON.stringify(r).slice(0, 600)); process.exit(1); }
  const cs = r.result.components;
  console.log('count', cs.length);
  for (const c of cs) console.log([c.designator, c.primitiveId, Math.round(c.x), Math.round(c.y), c.rotation, c.layer].join('|'));
}

// 100 x 25 mm 长条板布局表（单位 mil，y-up，板框 0..3937 x 0..984）
// 从左到右：输入 -> 输入滤波 -> U1 控制 -> 电位器 -> 功率级 -> 输出滤波 -> 输出
const LAYOUT = {
  CN1: [200, 492],
  C_IN1: [540, 720],
  C_IN2: [540, 264],
  C_IN3: [790, 720],
  C_IN4: [790, 264],
  R_EN: [1000, 820],
  R_OCSET: [1000, 700],
  R_RON: [1000, 580],
  R_TOFF: [1000, 460],
  C_SS: [1000, 340],
  U1: [1250, 520],
  R_FB1: [1250, 820],
  R_FB2: [1250, 220],
  C_VCC: [1470, 820],
  R_COMP: [1470, 700],
  C_COMP: [1470, 400],
  C_COMP2: [1470, 240],
  RV1: [1800, 520],
  C_BST: [2100, 760],
  Q1: [2100, 300],
  L1: [2320, 520],
  R_SNS: [2650, 520],
  C_OUT1: [3000, 720],
  C_OUT2: [3000, 264],
  CN2: [3500, 492],
};

if (cmd === 'ripup') {
  const r = call('pcb.route.rip_up', {});
  console.log(JSON.stringify(r.result || r.error).slice(0, 400));
}

if (cmd === 'fix3') {
  // 控制区两列拉开间距（120 -> 150 mil），给丝印留空间
  const list = call('pcb.components.list', {}).result.components;
  const targets = {
    R_EN: [980, 860], R_OCSET: [980, 710], R_RON: [980, 560], R_TOFF: [980, 410], C_SS: [980, 260],
    C_VCC: [1500, 860], R_COMP: [1500, 710], C_COMP: [1500, 560], C_COMP2: [1500, 260],
  };
  for (const d of Object.keys(targets)) {
    const c = list.find((x) => x.designator === d);
    const r = call('pcb.component.modify', { primitiveId: c.primitiveId, patch: { x: targets[d][0], y: targets[d][1] } });
    console.log(d, '->', targets[d].join(','), 'verified=' + ((r.result || {}).verified));
  }
  const rb = call('pcb.pour.rebuild', {});
  console.log('rebuild ->', JSON.stringify(rb.result || rb.error).slice(0, 200));
}

if (cmd === 'silk') {
  const r = call('pcb.silk.align', { offset: 12, spacing: 1.4 });
  const s = r.result || {};
  console.log('ok=' + r.ok, 'aligned=' + s.aligned, 'unresolved=' + s.unresolved, 'verified=' + s.verified);
  for (const u of s.unresolvedDetails || []) console.log('  unresolved', u.designator, (u.reason || '').slice(0, 90));
}

if (cmd === 'fix2') {
  const list = call('pcb.components.list', {}).result.components;
  const targets = { C_IN1: [500, 720], C_IN2: [500, 264], C_IN3: [800, 720], C_IN4: [800, 264] };
  for (const d of Object.keys(targets)) {
    const c = list.find((x) => x.designator === d);
    const r = call('pcb.component.modify', { primitiveId: c.primitiveId, patch: { x: targets[d][0], y: targets[d][1] } });
    console.log(d, '->', targets[d].join(','), 'verified=' + ((r.result || {}).verified));
  }
  const rb = call('pcb.pour.rebuild', {});
  console.log('rebuild ->', JSON.stringify(rb.result || rb.error).slice(0, 200));
}

if (cmd === 'fix1') {
  // 1) C_IN3 与 C_IN1 电解焊盘重叠 -> C_IN3 右移
  const list = call('pcb.components.list', {}).result.components;
  const c3 = list.find((c) => c.designator === 'C_IN3');
  const r1 = call('pcb.component.modify', { primitiveId: c3.primitiveId, patch: { x: 850, y: 720 } });
  console.log('C_IN3 ->', JSON.stringify(r1.result || r1.error).slice(0, 300));
  // 2) 刷新覆铜填充
  const r2 = call('pcb.pour.rebuild', {});
  console.log('rebuild ->', JSON.stringify(r2.result || r2.error).slice(0, 300));
}

if (cmd === 'routegnd') {
  const r = call('pcb.route.auto', { layers: [1, 2] });
  console.log(JSON.stringify(r).slice(0, 1500));
}

if (cmd === 'drcfull') {
  const fs = require('fs');
  const r = call('pcb.drc.check', {});
  fs.writeFileSync('_drc.json', JSON.stringify(r, null, 1));
  const leaves = [];
  (function walk(node) {
    if (!node || typeof node !== 'object') return;
    if (Array.isArray(node)) { for (const c of node) walk(c); return; }
    if (node.errorObjType) { leaves.push(node); return; }
    if (Array.isArray(node.list)) for (const c of node.list) walk(c);
  })((r.result || {}).violations);
  console.log('ok=' + r.ok, 'passed=' + ((r.result || {}).passed), 'leaves=' + leaves.length);
  const byType = {};
  for (const l of leaves) {
    const t = l.errorType + ' / ' + l.errorObjType;
    byType[t] = (byType[t] || 0) + 1;
    const e = (l.explanation && l.explanation.errData) || {};
    console.log([t, e.net || '', e.obj1Suffix || l.obj1 && l.obj1.suffix || '', e.obj2Suffix || l.obj2 && l.obj2.suffix || '', e.minDistance !== undefined ? 'd=' + e.minDistance : '', l.pos ? `@${Math.round(l.pos.x)},${Math.round(l.pos.y)}` : ''].join(' | ').slice(0, 200));
  }
  console.log(JSON.stringify(byType, null, 1));
}

if (cmd === 'pour') {
  const pts = [[12, 12], [3925, 12], [3925, 972], [12, 972]];
  for (const layer of [1, 2]) {
    const r = call('pcb.pour.create', { points: pts, net: 'GND', layer, fill: 'solid' });
    const s = r.result || r.error || {};
    console.log(`layer=${layer} ok=${r.ok} id=${s.primitiveId} verified=${s.verified} poured=${s.poured} rebuildError=${s.rebuildError || '-'} ${r.ok ? '' : JSON.stringify(r).slice(0, 300)}`);
  }
}

if (cmd === 'lines') {
  const r = call('pcb.line.list', {});
  const res = r.result || {};
  const ls = res.lines || res.tracks || res;
  console.log('ok=' + r.ok, 'n=' + (Array.isArray(ls) ? ls.length : JSON.stringify(res).slice(0, 300)));
  if (Array.isArray(ls)) {
    const nets = {};
    for (const l of ls) { const n = l.net || '-'; nets[n] = (nets[n] || 0) + 1; }
    console.log(JSON.stringify(nets));
  }
}

if (cmd === 'route') {
  const r = call('pcb.route.auto', { layers: [1, 2], ignoreNets: ['GND'] });
  console.log(JSON.stringify(r).slice(0, 4000));
}

if (cmd === 'drc') {
  const r = call('pcb.drc.check', {});
  const res = r.result || {};
  const v = res.violations || res;
  console.log('ok=' + r.ok, 'count=' + (Array.isArray(v) ? v.length : JSON.stringify(res).slice(0, 400)));
  if (Array.isArray(v)) for (const x of v.slice(0, 40)) console.log([x.type || x.rule || '?', x.message || x.description || '', x.layer || ''].join(' | ').slice(0, 220));
}

if (cmd === 'call') {
  const action = process.argv[3];
  let payload = {};
  if (process.argv[4]) { try { payload = JSON.parse(process.argv[4]); } catch (e) { console.log('bad json', e.message); process.exit(1); } }
  const r = call(action, payload);
  console.log(JSON.stringify(r).slice(0, 2000));
}

if (cmd === 'layout') {
  const dry = process.argv.includes('--dry');
  const r = call('pcb.components.list', {});
  if (!r.ok) { console.log('ERR', JSON.stringify(r).slice(0, 600)); process.exit(1); }
  const cs = r.result.components;
  const seen = new Set();
  let failures = 0;
  for (const c of cs) {
    const key = c.designator === 'R1' ? 'RV1' : c.designator;
    const t = LAYOUT[key];
    if (!t) { console.log('NO-TARGET', c.designator); failures++; continue; }
    seen.add(key);
    const patch = { x: t[0], y: t[1], rotation: 0 };
    if (c.designator === 'R1') patch.designator = 'RV1';
    if (dry) { console.log(`[dry] ${c.designator} -> ${JSON.stringify(patch)}`); continue; }
    const res = call('pcb.component.modify', { primitiveId: c.primitiveId, patch });
    const ok = res.ok && !res.error;
    if (!ok) failures++;
    const st = res.result || res.error || {};
    console.log(`${ok ? 'OK ' : 'ERR'} ${c.designator} -> ${key} ${JSON.stringify(patch)} verified=${st.verified} notApplied=${JSON.stringify(st.notApplied || null)}`);
  }
  for (const k of Object.keys(LAYOUT)) if (!seen.has(k)) console.log('MISSING-ON-BOARD', k);
  console.log('failures', failures);
}

if (cmd === 'pads') {
  const r = call('pcb.components.list', { includePads: true, pads: true });
  if (!r.ok) { console.log('ERR', JSON.stringify(r).slice(0, 600)); process.exit(1); }
  for (const c of r.result.components) {
    const p = (c.pads || []).map((q) => `${q.number || q.pad || '?'}=${q.net || q.netName || '-'}`);
    console.log(c.designator + ' :: ' + p.join(' '));
  }
}

if (cmd === 'nets') {
  const r = call('pcb.nets.list', {});
  if (!r.ok) { console.log('ERR', JSON.stringify(r).slice(0, 600)); process.exit(1); }
  const res = r.result;
  const arr = res.nets || res;
  console.log('nets', Array.isArray(arr) ? arr.length : 'obj:' + Object.keys(res).join(','));
  console.log(JSON.stringify(arr).slice(0, 3000));
}

if (cmd === 'geo') {
  const r = call('pcb.components.list', { includeBbox: true, includePads: true });
  if (!r.ok) { console.log('ERR', JSON.stringify(r).slice(0, 600)); process.exit(1); }
  for (const c of r.result.components) {
    const b = c.bbox && (c.bbox.width !== undefined ? `${Math.round(c.bbox.width)}x${Math.round(c.bbox.height)}` : JSON.stringify(c.bbox));
    console.log([c.designator, c.primitiveId, Math.round(c.x), Math.round(c.y), b || '-', (c.pads || []).length].join('|'));
  }
}

if (cmd === 'detail') {
  const r = call('pcb.components.list', {});
  if (!r.ok) { console.log('ERR', JSON.stringify(r).slice(0, 600)); process.exit(1); }
  for (const c of r.result.components) {
    console.log([c.designator, c.uniqueId, c.supplierId || '-', c.manufacturerId || '-', c.primitiveId].join('|'));
  }
}

if (cmd === 'move1') {
  const r = call('pcb.component.modify', { primitiveId: process.argv[3], patch: { x: +process.argv[4], y: +process.argv[5] } });
  console.log(JSON.stringify(r).slice(0, 900));
}
