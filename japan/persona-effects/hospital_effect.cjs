// 通院の帰り便ナビ（三重県 POC）のデータで、予約枠の選び方・後払い・1便ずらしの効果を試算する。
// 使い方: node hospital_effect.cjs ../hospital-return/web/data
// 計算はページ（japan/hospital-return/web）のモデルと同じ：診察が終わる時刻の分布（受療行動調査 R5）＋会計・薬（病院で30分／後払い5分）＋徒歩。
// Effect estimates from the 通院の帰り便ナビ POC data (Mie). Reuses the page's model functions.
const fs=require('fs');const path=require('path');
const DIR=process.argv[2];
const D={};for(const f of ['hospitals','stops','places','profiles','labels','pharmacies','feeds'])D[f]=JSON.parse(fs.readFileSync(path.join(DIR,f+'.json'),'utf8'));
const TY={tokutei:{w:[23.1,21.2,21.5,12.9,8.8]},dai:{w:[22.7,23.1,22.2,12.2,8.2]},chu:{w:[27.9,24.9,20.5,10.6,6.3]},sho:{w:[30.0,26.6,20.6,9.1,5.3]}};
function binsPMF(bins,len){const a=new Float64Array(len);let t=0;for(const [x,y,p] of bins){t+=p;for(let m=x;m<y;m++)a[m]+=p/(y-x)}for(let i=0;i<len;i++)a[i]/=t;return a}
const CONS=binsPMF([[0,5,28.1],[5,10,40.9],[10,20,15.0],[20,30,6.6],[30,45,4.0]],45);
const convC={};
function inHosp(t){if(convC[t])return convC[t];const w=TY[t].w;const rem=100-w.reduce((a,b)=>a+b,0);const W=binsPMF([[0,15,w[0]],[15,30,w[1]],[30,60,w[2]],[60,90,w[3]],[90,120,w[4]],[120,180,rem*3.6/9.6],[180,240,rem*1.6/9.6]],240);const o=new Float64Array(285);for(let i=0;i<240;i++){if(!W[i])continue;for(let j=0;j<45;j++)o[i+j]+=W[i]*CONS[j]}return convC[t]=o}
function htype(h){if(h.s.includes('三重大学病院'))return 'tokutei';if(h.b>=500)return 'dai';if(h.b>=100)return 'chu';return 'sho'}
function walkMap(h){if(!h._w)h._w=new Map(h.near.map(([s,d])=>[s,Math.round(2+d/50)]));return h._w}
function dests(h){if(h._d)return h._d;const m=new Map(),W=walkMap(h);
for(const [bs,dep,pi,li] of h.t){const p=D.profiles[pi],seen=new Set(),w=W.get(bs)??5;for(let k=0;k<p.length;k+=2){const pl=D.stops[p[k]][4];if(seen.has(pl))continue;seen.add(pl);let a=m.get(pl);if(!a){a=[];m.set(pl,a)}a.push({dep,arr:dep+p[k+1],bs,li,w,lv:dep-w})}}
for(const a of m.values()){a.sort((x,y)=>x.lv-y.lv||x.arr-y.arr);let b=a.length-1;for(let i=a.length-1;i>=0;i--){if(a[i].arr<=a[b].arr)b=i;a[i].sb=b}}
return h._d=m}
function lb(a,x){let lo=0,hi=a.length;while(lo<hi){const m=(lo+hi)>>1;if(a[m].lv<x)lo=m+1;else hi=m}return lo}
function lbn(a,x){let lo=0,hi=a.length;while(lo<hi){const m=(lo+hi)>>1;if(a[m]<x)lo=m+1;else hi=m}return lo}
function evalSlot(S,tail,a,pmf){const r={none:0,ew:0,pc:0,p15:0,p30:0,earr:0};
for(let k=0;k<pmf.length;k++){const p=pmf[k];if(p<1e-7)continue;const L=S+k+tail,i=lb(a,L);if(i>=a.length){r.none+=p;continue}const b=a[a[i].sb],w=b.lv-L;r.ew+=p*w;r.pc+=p;if(w<=15)r.p15+=p;if(w>30)r.p30+=p;r.earr+=p*b.arr}
if(r.pc){r.ew/=r.pc;r.p15/=r.pc;r.p30/=r.pc;r.earr/=r.pc}return r}
function groups(h){if(h._g)return h._g;const g=new Map(),W=walkMap(h);for(const [bs,dep,pi,li] of h.t){const pl=D.stops[D.profiles[pi][0]][4];let a=g.get(pl);if(!a){a=[];g.set(pl,a)}a.push({dep,lv:dep-(W.get(bs)??5),bs,li})}for(const a of g.values())a.sort((x,y)=>x.lv-y.lv);return h._g=g}
function avgW(lv,A,B){let s=0;for(let L=A;L<B;L++){const i=lbn(lv,L);s+=i<lv.length?Math.min(lv[i]-L,240):240}return s/(B-A)}
function hospStat(h,A,B){let best=null;for(const [pl,a] of groups(h)){const lv=a.map(x=>x.lv);const w=avgW(lv,A,B);if(!best||w<best.w)best={pl,a,w,lv}}return best}
function shifts(b,A,B){const out=[];const base=b.w;for(let i=0;i<b.a.length;i++){const t=b.a[i];if(t.dep<600||t.dep>900)continue;let bestD=null;for(let dd=-60;dd<=60;dd+=5){if(!dd)continue;const lv=b.lv.slice();lv[i]+=dd;lv.sort((x,y)=>x-y);const w=avgW(lv,A,B);if(!bestD||w<bestD.w)bestD={dd,w}}if(bestD&&bestD.w<base-0.5)out.push({t,...bestD})}return out.sort((x,y)=>x.w-y.w).slice(0,3)}
const mean=a=>a.reduce((s,x)=>s+x,0)/a.length;const med=a=>{const b=a.slice().sort((x,y)=>x-y);const n=b.length;return n%2?b[(n-1)/2]:(b[n/2-1]+b[n/2])/2};
// slots 8:30..15:00 step 30 within reception: morning slots up to r1 (reception end) if pm==0
const rows=[];
for(const h of D.hospitals){if(!h.t.length)continue;const pmf=inHosp(htype(h));const M=dests(h);
 const dl=[...M.entries()].filter(([pl,a])=>a.length>=4);if(!dl.length)continue;
 const per=[];
 for(const [pl,a] of dl){
  const slots=[];for(let S=510;S<=900;S+=30){if(h.pm===0&&h.r1&&S>h.r1)continue;slots.push(S)}
  const E=t=>new Map(slots.map(S=>[S,evalSlot(S,t,a,pmf)]));const E30=E(30),E5=E(5);
  const ok=slots.filter(S=>E30.get(S).pc>0.9&&E5.get(S).pc>0.9);if(ok.length<3)continue;
  for(const S of ok){const b=E30.get(S);
   const near=ok.filter(x=>Math.abs(x-S)<=60);const near30=ok.filter(x=>Math.abs(x-S)<=30);
   const pick=(E,ns)=>ns.map(x=>[x,E.get(x)]).sort((p,q)=>(q[1].p15-p[1].p15)||(p[1].ew-q[1].ew))[0];
   const [s1,a1]=pick(E30,near);const [s3,a3]=pick(E30,near30);const [s2,a2]=pick(E5,near);
   per.push({ew0:b.ew,p150:b.p15,p300:b.p30,tot0:b.earr-S,
     ew1:a1.ew,p151:a1.p15,p301:a1.p30,
     ew3:a3.ew,p153:a3.p15,
     ewP:E5.get(S).ew,p15P:E5.get(S).p15,totP:E5.get(S).earr-S,
     ew2:a2.ew,p152:a2.p15,p302:a2.p30,tot2:a2.earr-s2})}
 }
 if(!per.length)continue;
 const agg={};for(const k of Object.keys(per[0]))agg[k]=mean(per.map(x=>x[k]));
 rows.push({n:h.s,b:h.b,ty:htype(h),...agg});
}
const K=['ew0','ew3','ew1','ewP','ew2','p150','p153','p151','p15P','p152','p300','p301','p302','tot0','totP','tot2'];
const out={hospitals:rows.length};for(const k of K){out[k]=+mean(rows.map(r=>r[k])).toFixed(3);out[k+'_med']=+med(rows.map(r=>r[k])).toFixed(3)}
console.log(JSON.stringify(out,null,0));
// big hospitals >=200 beds
const big=rows.filter(r=>r.b>=200);const ob={n:big.length};for(const k of ['ew0','ew1','ew2','p150','p151','p152','tot0','tot2'])ob[k]=+mean(big.map(r=>r[k])).toFixed(2);console.log('big',JSON.stringify(ob));
// operator: one-trip shift effect, window 11-14
const ops=[];for(const h of D.hospitals){if(!h.t.length)continue;const b=hospStat(h,660,840);if(!b)continue;const s=shifts(b,660,840);ops.push({n:h.s,b:h.b,w:b.w,w1:s.length?s[0].w:b.w,dd:s.length?s[0].dd:0})}
const imp=ops.map(o=>o.w-o.w1);
console.log('ops',JSON.stringify({n:ops.length,over30:ops.filter(o=>o.w>30).length,improve5:imp.filter(x=>x>=5).length,improve10:imp.filter(x=>x>=10).length,medImpAmongOver30:med(ops.filter(o=>o.w>30).map(o=>o.w-o.w1)).toFixed(1),meanW:mean(ops.map(o=>o.w)).toFixed(1),meanW1:mean(ops.map(o=>o.w1)).toFixed(1)}));
console.log('top',JSON.stringify(ops.sort((x,y)=>(y.w-y.w1)-(x.w-x.w1)).slice(0,6).map(o=>[o.n,o.b,Math.round(o.w),Math.round(o.w1),o.dd])));
