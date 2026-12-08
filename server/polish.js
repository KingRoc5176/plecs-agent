// 精修：消除 4 个 marker-overlap（标号压器件/压标号），不改任何电气连接
// 用法: node polish.js <stage>   stage: cbst | u11 | u5 | cn1 | all
const { spawnSync } = require('child_process');

const GLOBAL = ['--project', '新辅助电源板', '--doc', '856991b18342f31c'];
const STAGE = process.argv[2] || 'all';

const failures = [];
let count = 0;
function run(args, label) {
  count++;
  const r = spawnSync('easyeda', args, { shell: true, encoding: 'utf8' });
  const out = (r.stdout || '') + (r.stderr || '');
  const ok = /"ok":\s*true/.test(out) && r.status === 0;
  if (!ok) {
    failures.push(label + ' :: ' + out.replace(/\s+/g, ' ').slice(0, 300));
    console.log('FAIL ' + label);
  } else {
    console.log('ok   ' + label);
  }
  return ok;
}

// 1) C_BST: PGND 汇流尾段 610 -> 585，GND 旗改向上 15
//    旧旗 anchor=(610,610) r90 体块 610.5..629.5 × 600.5..619.5，正好压在 C_BST 本体
//    (609.5..630.5 × 591.5..608.5) 与自己的位号 (610..638 × 610..620) 上
function stageCbst() {
  run(['sch', 'prim-delete', '--ids', '210ef7eb93d10fb9,95257040d9571b08'].concat(GLOBAL), 'cbst del flag+comb');
  for (const p of [
    [[545, 610], [560, 610]], [[545, 620], [560, 620]],
    [[545, 630], [560, 630]], [[545, 640], [560, 640]],
    [[560, 610], [560, 640]], [[560, 610], [585, 610]],
  ]) {
    run(['sch', 'wire', '--points', JSON.stringify(p)].concat(GLOBAL), 'cbst wire ' + JSON.stringify(p));
  }
  run(['sch', 'connect', '--x', '585', '--y', '610', '--kind', 'pgnd', '--net', 'GND',
       '--direction', 'up', '--offset', '15'].concat(GLOBAL), 'cbst flag GND@585,610 up15');
}

// 2) U1:11(AGND): 拆掉压 C_SS/R_COMP 的旗子，改走真线并入左侧 GND 竖母线(340,585)
//    走廊 y=590 夹在 R_COMP 本体下沿(584.5) 与 C_SS 本体上沿(591.5) 之间
function stageU11() {
  run(['sch', 'prim-delete', '--ids', '32f067fa385da0dc,773676ff4dd4f89a'].concat(GLOBAL), 'u11 del flag+stub');
  for (const p of [
    [[430, 590], [360, 590]], [[360, 590], [360, 585]], [[360, 585], [340, 585]],
  ]) {
    run(['sch', 'wire', '--points', JSON.stringify(p)].concat(GLOBAL), 'u11 wire ' + JSON.stringify(p));
  }
}

// 3) U1:5(PGND): GND 旗 offset 40 -> 48，让开 U1:4 的 VIN 旗(体块 404.5..410.5 × 654.5..665.5)
function stageU5() {
  run(['sch', 'prim-delete', '--ids', '314f8149568b3635,bd0ff62fc61c9ff4'].concat(GLOBAL), 'u5 del flag+stub');
  run(['sch', 'connect', '--pin', 'U1:5', '--kind', 'pgnd', '--net', 'GND',
       '--offset', '48'].concat(GLOBAL), 'u5 flag GND offset48');
}

// 4) CN1:2(GND): offset 45 -> 60，让开 CN1:1 的 VIN 旗(体块 94.5..100.5 × 899.5..910.5)
function stageCn1() {
  run(['sch', 'prim-delete', '--ids', 'ab47709ece854aba,062e5ea05afdd077'].concat(GLOBAL), 'cn1 del flag+stub');
  run(['sch', 'connect', '--pin', 'CN1:2', '--kind', 'gnd', '--net', 'GND',
       '--offset', '60'].concat(GLOBAL), 'cn1 flag GND offset60');
}

const stages = { cbst: stageCbst, u11: stageU11, u5: stageU5, cn1: stageCn1 };
if (STAGE === 'all') { stageCbst(); stageU11(); stageU5(); stageCn1(); }
else if (stages[STAGE]) stages[STAGE]();
else { console.log('stages: cbst | u11 | u5 | cn1 | all'); process.exit(0); }

console.log('\n== ' + count + ' commands, ' + failures.length + ' failures ==');
failures.forEach(function (f) { console.log(' - ' + f); });
