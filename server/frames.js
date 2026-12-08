// 生成 sch frame apply 所需的 frame JSON（schemaVersion:1）
// 分组依据：功能相近 + 实机位置；矩形由器件中心 ± 半径外扩得到，不移动任何器件
const fs = require('fs');

const j = JSON.parse(fs.readFileSync('_list.json', 'utf8').replace(/^\uFEFF/, '').replace(/\u0000/g, ''));
const pp = (j.result || j).pagePrimitives || {};
const comps = pp.components || [];

const GROUPS = [
  { id: 'F1', title: '输入滤波', pad: 26, rect: { minX: 124, minY: 705, maxX: 371, maxY: 928 }, titleY: 730, members: ['CN1', 'C_IN1', 'C_IN2', 'C_IN3', 'C_IN4'] },
  { id: 'F2', title: 'UCx84x 控制与反馈', pad: 26, rect: { minX: 100, minY: 354, maxX: 646, maxY: 702 }, members: ['U1', 'R_EN', 'R_TOFF', 'R_RON', 'R_OCSET', 'C_SS', 'C_VCC', 'C_BST', 'R_COMP', 'C_COMP', 'C_COMP2', 'R_FB1', 'R_FB2', 'RV1'] },
  { id: 'F3', title: '功率级', pad: 26, rect: { minX: 734, minY: 514, maxX: 856, maxY: 700 }, titleY: 692, members: ['Q1', 'L1', 'R_SNS'] },
  { id: 'F4', title: '输出', pad: 26, members: ['CN2', 'C_OUT1', 'C_OUT2'] },
];

const byDes = {};
for (const c of comps) if (c.designator) byDes[c.designator] = c;

const frames = [];
let miss = [];
for (const g of GROUPS) {
  let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity, n = 0;
  for (const d of g.members) {
    const c = byDes[d];
    if (!c) { miss.push(d); continue; }
    n++;
    minX = Math.min(minX, c.x); maxX = Math.max(maxX, c.x);
    minY = Math.min(minY, c.y); maxY = Math.max(maxY, c.y);
  }
  if (!n) { console.log('FAIL 组无成员: ' + g.title); continue; }
  const r = g.rect ? Object.assign({}, g.rect) : {
    minX: Math.round(minX - g.pad), minY: Math.round(minY - g.pad),
    maxX: Math.round(maxX + g.pad), maxY: Math.round(maxY + g.pad),
  };
  frames.push({ id: g.id, title: g.title, rect: r, titleX: r.minX + 10, titleY: g.titleY != null ? g.titleY : r.maxY - 8, fontSize: 20, color: '#AA00AA', lineType: 1 });
}
if (miss.length) console.log('缺器件: ' + miss.join(','));

const doc = { schemaVersion: 1, documentId: '856991b18342f31c', frames };
fs.writeFileSync('_frames.json', JSON.stringify(doc, null, 1), 'utf8');
for (const f of frames) console.log(f.id, f.title, JSON.stringify(f.rect));
// 两两重叠自检
for (let i = 0; i < frames.length; i++) for (let k = i + 1; k < frames.length; k++) {
  const a = frames[i].rect, b = frames[k].rect;
  const ox = Math.min(a.maxX, b.maxX) - Math.max(a.minX, b.minX);
  const oy = Math.min(a.maxY, b.maxY) - Math.max(a.minY, b.minY);
  if (ox > 0 && oy > 0) console.log('WARN 重叠 ' + frames[i].title + ' ↔ ' + frames[k].title + ' ' + ox + 'x' + oy);
}
