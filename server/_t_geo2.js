const fs=require('fs');
let raw=fs.readFileSync('_t_geo2.json','utf8');
if(raw.charCodeAt(0)===0xFEFF) raw=raw.slice(1);
const g=JSON.parse(raw).result;
const W=g.wires;
const P=(w)=>`id=${w.primitiveId} seg=${w.segmentIndex} (${w.x0},${w.y0})->(${w.x1},${w.y1})`;
console.log('wires',W.length);
console.log('--- zero-length ---');
W.filter(w=>Math.abs(w.x1-w.x0)<1&&Math.abs(w.y1-w.y0)<1).forEach(w=>console.log(P(w)));
console.log('--- U1 left horizontal stubs x1<=450, y 520..720 ---');
W.filter(w=>w.y0===w.y1&&w.y0>=520&&w.y0<=720&&Math.max(w.x0,w.x1)<=450&&Math.min(w.x0,w.x1)>=300).sort((a,b)=>b.y0-a.y0).forEach(w=>console.log(P(w)));
console.log('--- L1 row y 585..615 ---');
W.filter(w=>((w.y0===w.y1)&&w.y0>=585&&w.y0<=615)||((w.x0===w.x1)&&w.x0>=600&&w.x0<=820&&Math.max(w.y0,w.y1)>585&&Math.min(w.y0,w.y1)<615)).filter(w=>Math.max(w.x0,w.x1)>600&&Math.min(w.x0,w.x1)<830).forEach(w=>console.log(P(w)));
console.log('--- near (900,760) ---');
W.filter(w=>Math.min(w.x0,w.x1)<910&&Math.max(w.x0,w.x1)>890&&Math.min(w.y0,w.y1)<766&&Math.max(w.y0,w.y1)>754).forEach(w=>console.log(P(w)));
console.log('--- verticals x 730..800 ---');
W.filter(w=>w.x0===w.x1&&w.x0>=730&&w.x0<=800&&Math.abs(w.y1-w.y0)>20).forEach(w=>console.log(P(w)));
console.log('--- verticals x 620..700 ---');
W.filter(w=>w.x0===w.x1&&w.x0>=620&&w.x0<=700&&Math.abs(w.y1-w.y0)>20).forEach(w=>console.log(P(w)));

const wires=g.wires||[];
console.log('keys',Object.keys(g),'wires',wires.length);
function seg(w){ // normalize to array of points
  const l=w.line||w.points||w.polyline||w.segments;
  if(!l) return [];
  if(typeof l[0]==='number'){ const p=[]; for(let i=0;i<l.length;i+=2)p.push([l[i],l[i+1]]); return p;}
  return l.map(p=>Array.isArray(p)?p:[p.x,p.y]);
}
// 1. zero-length wires
console.log('--- zero length ---');
for(const w of wires){ const p=seg(w); for(let i=0;i<p.length-1;i++){ const d=Math.hypot(p[i+1][0]-p[i][0],p[i+1][1]-p[i][1]); if(d<1) console.log('id',w.primitiveId||w.id,JSON.stringify(p)); } }
// 2. wires touching U1 left pin row area
console.log('--- near x<=440, 530<=y<=720 ---');
for(const w of wires){ const p=seg(w); for(let i=0;i<p.length-1;i++){
  const a=p[i],b=p[i+1]; const x0=Math.min(a[0],b[0]),x1=Math.max(a[0],b[0]),y0=Math.min(a[1],b[1]),y1=Math.max(a[1],b[1]);
  if(x1<=445 && y0>=530 && y1<=725 && (y1-y0)<=2){ console.log('id',(w.primitiveId||w.id),'y',y0,'x',x0,'..',x1); }
}}
// 3. L1 row
console.log('--- y 590..610, x 600..820 ---');
for(const w of wires){ const p=seg(w); for(let i=0;i<p.length-1;i++){
  const a=p[i],b=p[i+1]; const x0=Math.min(a[0],b[0]),x1=Math.max(a[0],b[0]),y0=Math.min(a[1],b[1]),y1=Math.max(a[1],b[1]);
  if(y1<=612&&y0>=588&&x1>600&&x0<820){ console.log('id',(w.primitiveId||w.id),'x',x0,'..',x1,'y',y0,'..',y1); }
}}
// 4. near 900,760
console.log('--- near (900,760) ---');
for(const w of wires){ const p=seg(w); for(const pt of p){ if(Math.abs(pt[0]-900)<40&&Math.abs(pt[1]-760)<12) { console.log('id',(w.primitiveId||w.id),JSON.stringify(p)); break; } } }
// 5. x 740..790 vertical wires
console.log('--- x 735..800 verticals ---');
for(const w of wires){ const p=seg(w); for(let i=0;i<p.length-1;i++){ const a=p[i],b=p[i+1];
  if(Math.abs(a[0]-b[0])<1 && a[0]>735 && a[0]<800 && Math.abs(a[1]-b[1])>20) console.log('id',(w.primitiveId||w.id),'x',a[0],'y',a[1],'..',b[1]); }}
