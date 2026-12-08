const fs = require('fs');
function load(p){ let r = fs.readFileSync(p,'utf8'); if(r.charCodeAt(0)===0xFEFF) r=r.slice(1); return JSON.parse(r); }
const geo = load('_t_geo5.json'); const g = geo.result || geo;
const read = load('_t_read.json'); const rc = (read.result && read.result.components) || read.components;

const W = 150, H = 110;
const occ = [];
(g.parts || []).forEach(p => { const b = p.bbox; if(!b) return; occ.push([b.minX-25, b.maxX+25, b.minY-25, b.maxY+25]); });
rc.filter(c => /netflag|netport|netlabel/.test(c.componentType||'')).forEach(c => occ.push([c.x-45, c.x+45, c.y-45, c.y+45]));
(g.wires || []).forEach(w => { const xs=[w.x0,w.x1].sort((a,b)=>a-b), ys=[w.y0,w.y1].sort((a,b)=>a-b); occ.push([xs[0]-12, xs[1]+12, ys[0]-12, ys[1]+12]); });

function clear(x, y){
  let best = 1e9;
  for (const o of occ){
    const dx = Math.max(o[0]-(x+W), x-(o[1]));
    const dy = Math.max(o[2]-(y+H), y-(o[3]));
    if (dx < 0 && dy < 0) return -1;
    best = Math.min(best, Math.max(dx, dy));
  }
  return best;
}
const res = [];
for (let x = 150; x + W <= 1130; x += 10)
  for (let y = 210; y + H <= 960; y += 10){
    const c = clear(x, y);
    if (c >= 20) res.push([c, x, y]);
  }
res.sort((a,b) => b[0]-a[0] || b[2]-a[2] || a[1]-b[1]);
console.log('occupied rects', occ.length, 'candidates', res.length);
res.slice(0, 14).forEach(r => console.log('clear', String(r[0]).padStart(4), 'x', String(r[1]).padStart(4), 'y', String(r[2]).padStart(4), '-> box', r[1], r[1]+W, r[2], r[2]+H));
