// 新辅助电源板 原理图重排（声明式坐标表 -> easyeda CLI 批量下发）
// 用法: node rebuild.js <stage>  stage: dryclear | clear | move | pincheck | wire
const { spawnSync } = require('child_process');

const WIN = '29cef377-137d-434a-939f-a3f3ffefd742';
const DOC = '856991b18342f31c';
// daemon 重启后 windowId 会变，路由改用工程名（唯一）
const GLOBAL = ['--project', '新辅助电源板', '--doc', DOC];
const STAGE = process.argv[2] || 'help';

const ID = {
  U1: '477902572e08029e', L1: 'd50c86b48811d895', R_FB2: '3a1f3bbbebd75c4c',
  RV1: 'e2cd33c56168845f', C_BST: '94a960e89147a86e', C_SS: 'c1a8056ea3a1bc70',
  C_IN1: '8dfd54ac760b6b76', C_IN2: '3c935baaa5bb18aa', C_IN3: '97923680b36de0cb',
  C_OUT1: 'e42cf88f16fd6a1e', C_OUT2: '6b7323dadd89e2ea', C_IN4: 'c7b822f0f6b518fa',
  C_COMP2: 'd4a57ca1125205ef', R_FB1: '3e3d6c39abc1471a', R_EN: 'f495dac859f8f85f',
  R_OCSET: '7eaf6ff8f366fc2c', R_RON: 'aa85a1b2a9238439', R_TOFF: '1cc0adfea327d69b',
  R_COMP: 'c4520799d5299ded', CN1: '37041a30d719db94', CN2: '008361332878cf05',
  Q1: '87cec6a0f44e1f20', R_SNS: '75bb05abe917f6ea', C_VCC: 'bcff12ef26931aad',
  C_COMP: '1c2894c1245e5a82',
};
const PART_IDS = Object.values(ID).join(',');

// 重排表 [id, x, y, rotation]；U1 原地不动（左侧 x=430 16 脚，右侧 x=545 17~32 脚，顶排 y=710 33~35 脚）
const MOVES = [
  [ID.L1,      760, 650, 0],
  [ID.R_FB2,   260, 380, 0],
  [ID.RV1,     200, 380, 0],
  [ID.R_FB1,   140, 380, 0],
  [ID.C_BST,   620, 600, 0],
  [ID.C_SS,    400, 600, 180],
  [ID.R_EN,    380, 670, 0],
  [ID.R_OCSET, 380, 630, 180],
  [ID.R_RON,   380, 620, 180],
  [ID.R_TOFF,  380, 610, 180],
  [ID.R_COMP,  385, 580, 180],
  [ID.C_COMP,  320, 580, 180],
  [ID.C_COMP2, 150, 470, 0],
  [ID.C_IN1,   345, 900, 0],
  [ID.C_IN2,   345, 840, 0],
  [ID.C_IN3,   345, 780, 0],
  [ID.C_IN4,   345, 720, 0],
  [ID.C_OUT2,  940, 690, 0],
  [ID.C_VCC,   600, 560, 180],
  [ID.Q1,      760, 540, 0],
  [ID.R_SNS,   830, 650, 0],
  [ID.CN1,     150, 900, 0],
  [ID.CN2,    1080, 760, 0],
];

// 引脚校验表：旋转后每个引脚应落在的坐标（布线前必须全部命中）
const EXPECT = {
  'L1:1': [740, 650], 'L1:2': [780, 650],
  'R_SNS:1': [810, 650], 'R_SNS:2': [850, 650],
  'C_BST:1': [600, 600], 'C_BST:2': [640, 600],
  'C_SS:1': [420, 600], 'C_SS:2': [380, 600],
  'R_EN:1': [360, 670], 'R_EN:2': [400, 670],
  'R_OCSET:1': [400, 630], 'R_OCSET:2': [360, 630],
  'R_RON:1': [400, 620], 'R_RON:2': [360, 620],
  'R_TOFF:1': [400, 610], 'R_TOFF:2': [360, 610],
  'R_COMP:1': [405, 580], 'R_COMP:2': [365, 580],
  'C_COMP:1': [335, 580], 'C_COMP:2': [305, 580],
  'C_COMP2:1': [130, 470], 'C_COMP2:2': [170, 470],
  'R_FB1:1': [120, 380], 'R_FB1:2': [160, 380],
  'R_FB2:1': [240, 380], 'R_FB2:2': [280, 380],
  'RV1:1': [220, 380], 'RV1:2': [200, 400], 'RV1:3': [180, 380],
  'C_IN1:1': [325, 900], 'C_IN1:2': [365, 900],
  'C_IN2:1': [325, 840], 'C_IN2:2': [365, 840],
  'C_IN3:1': [325, 780], 'C_IN3:2': [365, 780],
  'C_IN4:1': [325, 720], 'C_IN4:2': [365, 720],
  'C_OUT1:1': [920, 620], 'C_OUT1:2': [960, 620],
  'C_OUT2:1': [920, 690], 'C_OUT2:2': [960, 690],
  'C_VCC:1': [620, 560], 'C_VCC:2': [580, 560],
  'Q1:1': [720, 540], 'Q1:2': [760, 500], 'Q1:3': [760, 580],
  'CN1:1': [130, 905], 'CN1:2': [130, 895],
  'CN2:1': [1060, 765], 'CN2:2': [1060, 755],
};

// 导线表（不写 --net，避免生成 Name 标签；连接完全由几何决定）
const WIRES = [
  // ---- 左侧 ----
  [[410, 680], [410, 690]], [[410, 690], [430, 690]], [[410, 680], [430, 680]], // DVIN 1/2
  [[400, 670], [430, 670]],                                                     // EN
  [[400, 630], [430, 630]], [[400, 620], [430, 620]], [[400, 610], [430, 610]],  // OCSET/RON/TOFF
  [[360, 630], [340, 630]], [[360, 620], [340, 620]], [[360, 610], [340, 610]],
  [[340, 600], [340, 630]],                                                     // 左 GND 竖母线
  [[420, 600], [430, 600]], [[380, 600], [340, 600]],                           // SS
  [[365, 580], [335, 580]], [[305, 580], [285, 580]],                          // COMP_RC / C_COMP 地
  // FB 分压: VOUT-R_FB1-(FBT)-RV1-(FB)-R_FB2-GND，FB 节点下引到 U1:13
  [[160, 380], [180, 380]], [[220, 380], [240, 380]],
  [[230, 380], [230, 570]], [[230, 570], [430, 570]], [[200, 400], [230, 400]],
  // 输入电容: VIN / GND 两条竖母线
  [[290, 720], [290, 900]], [[400, 720], [400, 900]],
  [[325, 720], [290, 720]], [[365, 720], [400, 720]],
  [[325, 780], [290, 780]], [[365, 780], [400, 780]],
  [[325, 840], [290, 840]], [[365, 840], [400, 840]],
  [[325, 900], [290, 900]], [[365, 900], [400, 900]],
  // ---- 右侧 ----
  [[545, 660], [560, 660]], [[545, 670], [560, 670]],                            // DVIN 29~32 汇流
  [[545, 680], [560, 680]], [[545, 690], [560, 690]],
  [[560, 660], [560, 690]],
  [[545, 650], [740, 650]],                                                      // SW -> L1
  [[545, 610], [560, 610]], [[545, 620], [560, 620]],                            // PGND 27~24 汇流
  [[545, 630], [560, 630]], [[545, 640], [560, 640]],
  [[560, 610], [560, 640]], [[560, 610], [595, 610]],
  [[545, 590], [690, 590]], [[545, 580], [690, 580]], [[690, 580], [690, 650]],   // SW 21/22
  [[545, 560], [580, 560]],                                                      // VCC -> C_VCC
  [[545, 540], [720, 540]],                                                      // NDRV -> Q1 栅极
  [[545, 600], [600, 600]], [[640, 600], [660, 600]], [[660, 600], [660, 650]],   // BST
  // 输出链: L1 -> R_SNS -> VOUT 竖母线 -> C_OUT / CN2
  [[780, 650], [795, 650]], [[795, 650], [810, 650]],
  [[850, 650], [880, 650]], [[880, 620], [880, 690]],
  [[880, 620], [920, 620]], [[880, 690], [920, 690]],
  // 顶排 SW(34) 绕行并入主线
  [[490, 710], [490, 760]], [[490, 760], [690, 760]], [[690, 760], [690, 650]],
  // VOUT 母线向上引一段放标号
  [[880, 690], [880, 720]],
];

// 引脚+标号（--pin 定位，方向缺省取符号实测外法向）[pin, kind, net, offset, dir?]
const PINFLAGS = [
  ['U1:16', 'net_label', 'LX', 35],
  ['U1:15', 'power', 'VOUT', 60],
  ['U1:14', 'gnd', 'GND', 45],
  ['U1:11', 'agnd', 'GND', 25],
  ['U1:6', 'gnd', 'GND', 20],
  ['U1:5', 'pgnd', 'GND', 40],
  ['U1:20', 'pgnd', 'GND', 25],
  ['U1:33', 'power', 'VIN', 20],
  ['U1:35', 'pgnd', 'GND', 20],
  ['U1:4', 'power', 'VIN', 15],
  ['CN1:1', 'power', 'VIN', 25],
  ['CN1:2', 'gnd', 'GND', 45],
  ['CN2:1', 'power', 'VOUT', 25],
  ['CN2:2', 'gnd', 'GND', 45],
  ['R_EN:1', 'power', 'VIN', 20],
  ['C_VCC:1', 'gnd', 'GND', 25],
  ['Q1:3', 'power', 'VIN', 20],
  ['Q1:2', 'power', 'VCC', 20],
  ['R_FB1:1', 'power', 'VOUT', 20],
  ['R_FB2:2', 'gnd', 'GND', 45],
  ['C_COMP2:1', 'net_label', 'COMP', 25],
  ['C_COMP2:2', 'gnd', 'GND', 25],
  ['C_OUT1:2', 'gnd', 'GND', 25],
  ['C_OUT2:2', 'gnd', 'GND', 25],
];

// 带网名的导线（并联去耦电容只能靠同名网标签合网）[points, net]
const NAMED_WIRES = [
  [[[405, 580], [430, 580]], 'COMP'],
];

// 导线端点+标号（无引脚可挂）[x, y, kind, net, dir, offset]
const PTFLAGS = [
  [410, 690, 'power', 'VIN', 'left', 20],
  [340, 600, 'gnd', 'GND', 'down', 15],
  [290, 900, 'power', 'VIN', 'up', 20],
  [400, 900, 'gnd', 'GND', 'up', 20],
  [560, 690, 'power', 'VIN', 'up', 20],
  [595, 610, 'pgnd', 'GND', 'right', 15],
  [795, 650, 'net_label', 'LX', 'down', 15],
  [285, 580, 'gnd', 'GND', 'left', 15],
  [565, 560, 'power', 'VCC', 'down', 10],
  [880, 720, 'power', 'VOUT', 'up', 15],
];

// ---- 执行器 ----
const failures = [];
let count = 0;
function run(args, label) {
  count++;
  const r = spawnSync('easyeda', args, { shell: true, encoding: 'utf8' });
  const out = (r.stdout || '') + (r.stderr || '');
  const ok = /"ok":\s*true/.test(out) && r.status === 0;
  if (!ok) {
    failures.push(label + ' :: ' + out.replace(/\s+/g, ' ').slice(0, 260));
    console.log('FAIL ' + label);
  } else {
    console.log('ok   ' + label);
  }
  return ok;
}

function stagePincheck() {
  const snap = process.argv[3] || '_conn_after.json';
  const t = require('fs').readFileSync(snap, 'utf8').replace(/^\uFEFF/, '').replace(/\u0000/g, '');
  const j = JSON.parse(t.slice(t.indexOf('{')));
  const got = {};
  for (const c of (j.components || [])) {
    for (const p of (c.pins || [])) got[c.ref + ':' + p.number] = [p.x, p.y];
  }
  let bad = 0;
  for (const key of Object.keys(EXPECT)) {
    const want = EXPECT[key];
    const have = got[key];
    if (!have) { console.log('MISSING ' + key); bad++; continue; }
    if (Math.abs(have[0] - want[0]) > 0.5 || Math.abs(have[1] - want[1]) > 0.5) {
      console.log('MISMATCH ' + key + ' want ' + want.join(',') + ' got ' + have.join(','));
      bad++;
    }
  }
  console.log('pincheck: ' + (Object.keys(EXPECT).length - bad) + ' ok / ' + bad + ' bad');
}

if (STAGE === 'dryclear') {
  run(['sch', 'clear', '--dry-run', '--preserve-parts', '--part-ids', PART_IDS].concat(GLOBAL), 'clear-dryrun');
} else if (STAGE === 'clear') {
  run(['sch', 'clear', '--preserve-parts', '--part-ids', PART_IDS].concat(GLOBAL), 'clear');
} else if (STAGE === 'move') {
  for (const m of MOVES) {
    run(['sch', 'modify', '--id', m[0], '--x', String(m[1]), '--y', String(m[2]),
         '--rotation', String(m[3])].concat(GLOBAL), 'move ' + m[1] + ',' + m[2] + ' r' + m[3]);
  }
} else if (STAGE === 'fix') {
  // RV1 滑动端（pin2 朝上）必须沿轴向上出线，再折向 FB 竖线
  run(['sch', 'wire', '--points', '[[200,400],[200,430]]'].concat(GLOBAL), 'wire rv1 wiper up');
  run(['sch', 'wire', '--points', '[[200,430],[230,430]]'].concat(GLOBAL), 'wire rv1 wiper over');
  // U1 顶排引脚外法向为向上，标号不能强制左右
  run(['sch', 'connect', '--pin', 'U1:33', '--kind', 'power', '--net', 'VIN', '--offset', '20'].concat(GLOBAL), 'connect U1:33 VIN');
  run(['sch', 'connect', '--pin', 'U1:35', '--kind', 'pgnd', '--net', 'GND', '--offset', '20'].concat(GLOBAL), 'connect U1:35 GND');
} else if (STAGE === 'fix2') {
  // COMP: R_COMP/C_COMP 左移 10，把 25 长的网段写成 COMP 网，与 C_COMP2 侧标签合网
  run(['sch', 'modify', '--id', ID.R_COMP, '--x', '385', '--y', '580', '--rotation', '180'].concat(GLOBAL), 'fix2 move R_COMP');
  run(['sch', 'modify', '--id', ID.C_COMP, '--x', '320', '--y', '580', '--rotation', '180'].concat(GLOBAL), 'fix2 move C_COMP');
  run(['sch', 'prim-delete', '--ids', 'cd2d9e7f35558ee8,a5b041aeded512da,0675159f2625da17,4d78381adfcab702,fcfff8669a20777a'].concat(GLOBAL), 'fix2 del comp old wires+flag');
  run(['sch', 'wire', '--points', '[[405,580],[430,580]]', '--net', 'COMP'].concat(GLOBAL), 'fix2 wire COMP named');
  run(['sch', 'wire', '--points', '[[365,580],[335,580]]'].concat(GLOBAL), 'fix2 wire COMP_RC');
  run(['sch', 'wire', '--points', '[[305,580],[285,580]]'].concat(GLOBAL), 'fix2 wire C_COMP gnd');
  run(['sch', 'connect', '--x', '285', '--y', '580', '--kind', 'gnd', '--net', 'GND', '--direction', 'left', '--offset', '15'].concat(GLOBAL), 'fix2 flag GND@285,580');
  // VCC: Q1:2 侧已有 VCC 标号，给 C_VCC/U1:19 节点补同名标号
  run(['sch', 'prim-delete', '--ids', '6a59e6f78300f7d0'].concat(GLOBAL), 'fix2 del vcc wire');
  run(['sch', 'wire', '--points', '[[545,560],[565,560]]'].concat(GLOBAL), 'fix2 wire vcc a');
  run(['sch', 'wire', '--points', '[[565,560],[580,560]]'].concat(GLOBAL), 'fix2 wire vcc b');
  run(['sch', 'connect', '--x', '565', '--y', '560', '--kind', 'power', '--net', 'VCC', '--direction', 'down', '--offset', '10'].concat(GLOBAL), 'fix2 flag VCC@565,560');
  // VOUT: 输出母线补 VOUT 标号
  run(['sch', 'wire', '--points', '[[880,690],[880,720]]'].concat(GLOBAL), 'fix2 wire vout riser');
  run(['sch', 'connect', '--x', '880', '--y', '720', '--kind', 'power', '--net', 'VOUT', '--direction', 'up', '--offset', '15'].concat(GLOBAL), 'fix2 flag VOUT@880,720');
  // VIN: U1:4 DVIN 漏连
  run(['sch', 'connect', '--pin', 'U1:4', '--kind', 'power', '--net', 'VIN', '--offset', '15'].concat(GLOBAL), 'fix2 flag U1:4 VIN');
} else if (STAGE === 'pincheck') {
  stagePincheck();
  process.exit(0);
} else if (STAGE === 'wire') {
  for (const pts of WIRES) {
    const arg = JSON.stringify(pts);
    run(['sch', 'wire', '--points', arg].concat(GLOBAL), 'wire ' + arg);
  }
  for (const nw of NAMED_WIRES) {
    const arg = JSON.stringify(nw[0]);
    run(['sch', 'wire', '--points', arg, '--net', nw[1]].concat(GLOBAL), 'wire ' + nw[1] + ' ' + arg);
  }
  for (const f of PINFLAGS) {
    const a = ['sch', 'connect', '--pin', f[0], '--kind', f[1], '--net', f[2], '--offset', String(f[3])];
    if (f[4]) a.push('--direction', f[4]);
    run(a.concat(GLOBAL), 'connect ' + f[0] + ' ' + f[2]);
  }
  for (const f of PTFLAGS) {
    run(['sch', 'connect', '--x', String(f[0]), '--y', String(f[1]), '--kind', f[2],
         '--net', f[3], '--direction', f[4], '--offset', String(f[5])].concat(GLOBAL),
        'connect ' + f[3] + '@' + f[0] + ',' + f[1]);
  }
  run(['sch', 'no-connect', '--designator', 'U1', '--pin', '18'].concat(GLOBAL), 'nc U1:18');
} else {
  console.log('stages: dryclear | clear | move | pincheck | wire');
  process.exit(0);
}

console.log('\n== ' + count + ' commands, ' + failures.length + ' failures ==');
failures.forEach(function (f) { console.log(' - ' + f); });
