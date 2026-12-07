"""The interactive assessment report's page script and style (docs/V4_PLAN.md section 5). Plain strings, injected after the data constants.

JS in Python raw strings: a backslash-n is written as the two characters backslash, n -- never a real newline; every page is
syntax-checked with `new Function(src)` by qa/qa_assess_stage4.py.

The scenario arithmetic below is a line-for-line port of padb_assess.engine (effective_limits / fail_vector / evaluate /
clopper_pearson) and padb_assess.recommend.merge_decisions; qa/qa_assess_stage4.py holds the two to each other in a real
browser on every scenario it tries.
"""

CSS = r"""
:root{--bg:#fff;--fg:#1d2733;--mut:#667;--line:#c9d1da;--hd:#eef2f6;--acc:#0b5cab;--warn:#fff4d6;--warnb:#d9a400;--bad:#b3261e;--ok:#1a7f37;--inc:#8a94a0}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]){--bg:#14181d;--fg:#e6ebf0;--mut:#9aa6b2;--line:#34404c;--hd:#1d242c;--acc:#6aa9ee;--warn:#3a3114;--warnb:#a07c00;--bad:#ff8a80;--ok:#5fd07e;--inc:#7a8591}}
:root[data-theme="dark"]{--bg:#14181d;--fg:#e6ebf0;--mut:#9aa6b2;--line:#34404c;--hd:#1d242c;--acc:#6aa9ee;--warn:#3a3114;--warnb:#a07c00;--bad:#ff8a80;--ok:#5fd07e;--inc:#7a8591}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:14px/1.45 system-ui,Segoe UI,sans-serif}
header{padding:12px 16px;border-bottom:1px solid var(--line);display:flex;gap:12px;align-items:baseline;flex-wrap:wrap}
header h1{font-size:18px;margin:0}header .sub{color:var(--mut)}main{padding:12px 16px;max-width:1280px}
section{border:1px solid var(--line);border-radius:6px;margin:12px 0;padding:10px 12px}section>h2{font-size:15px;margin:0 0 8px}
label{margin-right:10px;white-space:nowrap}input[type=number],input[type=text],select{background:var(--bg);color:var(--fg);border:1px solid var(--line);border-radius:4px;padding:3px 6px;font:inherit}
input[type=number]{width:90px}button{background:var(--hd);color:var(--fg);border:1px solid var(--line);border-radius:4px;padding:4px 10px;cursor:pointer;font:inherit}
button:hover{border-color:var(--acc)}button.pri{background:var(--acc);color:#fff;border-color:var(--acc)}button:disabled{opacity:.5;cursor:default}
table{border-collapse:collapse;width:100%}th,td{border:1px solid var(--line);padding:3px 7px;text-align:left;vertical-align:top}th{background:var(--hd);font-weight:600}
td.n,th.n{text-align:right;font-variant-numeric:tabular-nums}tr.inc td{color:var(--inc);background:var(--hd)}td.dr-flag{color:#9a6700;font-weight:600}td.nm-not_normal{color:#b3261e;font-weight:600}td.nm-no_evidence_against{color:#157f3b}svg.qq{display:block}td.cap-capable{color:#157f3b;font-weight:600}td.cap-below{color:#b3261e;font-weight:600}td.cap-not_demonstrated{color:#9a6700;font-weight:600}tr.sel td{outline:2px solid var(--acc);outline-offset:-2px}
tr.clk{cursor:pointer}.note{background:var(--warn);border:1px solid var(--warnb);border-radius:4px;padding:6px 9px;margin:8px 0}.err{color:var(--bad);font-weight:600}
.mut{color:var(--mut)}.badge{display:inline-block;border-radius:10px;padding:0 8px;font-size:12px;border:1px solid var(--line)}
.b-remove{border-color:var(--bad);color:var(--bad)}.b-rerun{border-color:var(--warnb)}.b-keep{border-color:var(--ok);color:var(--ok)}
.up{color:var(--ok)}.down{color:var(--bad)}.row{display:flex;flex-wrap:wrap;gap:6px 12px;align-items:center;margin:4px 0}
#help{display:none}code,pre{font:12px ui-monospace,Consolas,monospace}pre{background:var(--hd);padding:6px;border-radius:4px;overflow:auto}
tr.flag td{background:var(--warn)}.chip{background:var(--warn);border:1px solid var(--warnb);border-radius:12px;padding:2px 10px}
"""

JS = r"""
(function(){
'use strict';
var META=ASSESS_META, ROWS=ASSESS_ROWS, N=ROWS.n, U=META.serials.length, S=META.slices.length;
var STATE_KEY='padb_assess:'+META.state_key;
var SERIAL_IX={}; META.serials.forEach(function(s,i){SERIAL_IX[s]=i;});
var scen={};            /* name -> scenario object (live; edits kept) */
var curName=null;       /* selected scenario */
var decisions=[];       /* the decisions state (recommended + manual), objects as in decisions.json */
var recsBy=ASSESS_RECS; /* scenario -> recommended decisions computed at build time */
var recsFor=null;       /* the scenario name the shown recommendations were computed for */
var selKey=null, byName='', edited={}, lastEval=null, lastErr='', targetPct=META.target_pct;

function isNum(v){return typeof v==='number'&&isFinite(v);}
function fin(a,i){var v=a[i];return (v===null||v===undefined)?NaN:v;}
function cols(){
  if(cols.c) return cols.c;
  function f(a){var o=new Float64Array(N);for(var i=0;i<N;i++){var v=a[i];o[i]=(v===null||v===undefined)?NaN:v;}return o;}
  cols.c={x:f(ROWS.x),v:f(ROWS.v),lh:f(ROWS.lh),ll:f(ROWS.ll),sh:f(ROWS.sh),sl:f(ROWS.sl),uh:f(ROWS.uh),ul:f(ROWS.ul),u:Int32Array.from(ROWS.u),s:Int32Array.from(ROWS.s),st:Int32Array.from(ROWS.st||new Array(N).fill(0)),dt:Int32Array.from(ROWS.dt||new Array(N).fill(0))};
  return cols.c;
}
function slKey(sl){var ks=Object.keys(sl||{}).sort(),o=[];ks.forEach(function(k){o.push(JSON.stringify(String(k))+':'+JSON.stringify(String(sl[k])));});return '{'+o.join(',')+'}';}

/* ---- scenario validation (formats.validate_scenarios + padb_limits.validate, the parts a page can get wrong) ---- */
function validRanges(rg){
  var out=[];
  for(var i=0;i<(rg||[]).length;i++){
    var e=rg[i],lo=Number(e.lo),hi=Number(e.hi);
    if(e.lo===''||e.hi===''||e.lo===null||e.hi===null||!isFinite(lo)||!isFinite(hi)) throw new Error('range '+(i+1)+': min and max must be numbers');
    if(lo>hi) throw new Error('range '+(i+1)+': min must not be above max');
    var up=(e.upper===null||e.upper===undefined||e.upper==='')?null:Number(e.upper), lw=(e.lower===null||e.lower===undefined||e.lower==='')?null:Number(e.lower);
    if((up!==null&&!isFinite(up))||(lw!==null&&!isFinite(lw))) throw new Error('range '+(i+1)+': upper / lower must be numbers or blank');
    if(up===null&&lw===null) throw new Error('range '+(i+1)+': give an upper and/or a lower limit');
    if(up!==null&&lw!==null&&lw>up) throw new Error('range '+(i+1)+': lower must not be above upper');
    out.push({lo:lo,hi:hi,upper:up,lower:lw,i:i});
  }
  out.sort(function(a,b){return a.lo-b.lo||a.i-b.i;});
  return out;
}
function uncTotal(u){
  if(u===undefined||u===null||u==='stored') return null;
  if(u.mode==='total'){var t=Number(u.value);if(u.value===''||!isFinite(t)||t<0) throw new Error('uncertainty total must be a number >= 0');return t;}
  if(u.mode==='split'){var a=Number(u.mu),b=Number(u.denv),c=Number(u.gb);
    if(!(isFinite(a)&&isFinite(b)&&isFinite(c))||u.mu===''||u.denv===''||u.gb===''||a<0||b<0||c<0) throw new Error('M.U., DEnv and G.B. must each be a number >= 0');return a+b+c;}
  throw new Error('uncertainty mode must be stored, total or split');
}
function numOrNull(v){if(v===null||v===undefined||v==='') return null;var n=Number(v);if(!isFinite(n)) throw new Error('spec must be a number or blank');return n;}

/* ---- effective limits (engine.effective_limits) ---- */
function effLimits(sc){
  var c=cols(),hi=new Float64Array(N),lo=new Float64Array(N);
  var gh=numOrNull(sc.spec_hi), gl=numOrNull(sc.spec_lo), rg=validRanges(sc.ranges||[]), tot=uncTotal(sc.uncertainty);
  for(var i=0;i<N;i++){
    var lh=c.lh[i],ll=c.ll[i],uh=c.uh[i],ul=c.ul[i];
    var u0h=isNaN(uh)?0:uh, u0l=isNaN(ul)?0:ul;
    var sh=isNaN(c.sh[i])?lh+u0h:c.sh[i], sl=isNaN(c.sl[i])?ll-u0l:c.sl[i];
    var oh=false,ol=false;
    if(gh!==null){sh=gh;oh=true;}
    if(gl!==null){sl=gl;ol=true;}
    for(var j=0;j<rg.length;j++){var e=rg[j];if(c.x[i]>=e.lo&&c.x[i]<=e.hi){if(e.upper!==null){sh=e.upper;oh=true;}if(e.lower!==null){sl=e.lower;ol=true;}}}
    /* a range that gives only one side leaves the other side as it was (numpy: where(mask, value, previous)) */
    var h,l;
    if(tot===null){h=(oh||isNaN(lh))?sh-u0h:lh; l=(ol||isNaN(ll))?sl+u0l:ll;}
    else{h=sh-tot;l=sl+tot;}
    if(isNaN(sh)&&isNaN(lh)) h=NaN;
    if(isNaN(sl)&&isNaN(ll)) l=NaN;
    hi[i]=h;lo[i]=l;
  }
  var basis=(tot===null)?'uncertainty as stored in the data (M.U.+DEnv+GB rolled into one number)'
    :'uncertainty '+Number(tot.toPrecision(6))+' typed ('+(sc.uncertainty.mode)+') -- an assumption, not stored data';
  return {hi:hi,lo:lo,basis:basis};
}

/* ---- Clopper-Pearson (stats.clopper_pearson): exact binomial bisection, log-space ---- */
var LF=[0];
function lfact(n){while(LF.length<=n) LF.push(LF[LF.length-1]+Math.log(LF.length));return LF[n];}
function binCdf(k,n,p){
  if(k<0) return 0; if(k>=n) return 1;
  var lp=Math.log(p),lq=Math.log(1-p),s=0,terms=[],mx=-Infinity;
  for(var i=0;i<=k;i++){var t=lfact(n)-lfact(i)-lfact(n-i)+i*lp+(n-i)*lq;terms.push(t);if(t>mx)mx=t;}
  for(var j=0;j<terms.length;j++) s+=Math.exp(terms[j]-mx);
  return Math.min(1,Math.exp(mx)*s);
}
function modeIx(a,k,n){var b=0,bc=-1;for(var j=0;j<n;j++){var v=a[k*n+j];if(v>bc){bc=v;b=j;}}return b;}
function bis(pred,lo,hi){for(var i=0;i<200;i++){var m=(lo+hi)/2;if(pred(m)) hi=m; else lo=m;}return (lo+hi)/2;}
function cp(k,n,conf){
  if(n<=0) return [null,null];
  var a=(1-conf)/2;
  var lo=(k===0)?0:bis(function(p){return (1-binCdf(k-1,n,p))>=a;},0,1);
  var hi=(k===n)?1:bis(function(p){return binCdf(k,n,p)<=a;},0,1);
  return [lo,hi];
}

/* ---- evaluate (engine.evaluate) ---- */
function evaluate(sc,removals){
  var c=cols(),e=effLimits(sc),pts=new Int32Array(S*U),fl=new Int32Array(S*U),mg=new Float64Array(S*U).fill(Infinity);
  var NS=META.stations.length,ND=META.dates.length,stc=new Int32Array(S*U*NS),dtc=new Int32Array(S*U*ND);
  for(var i=0;i<N;i++){
    var h=e.hi[i],l=e.lo[i];
    if(isNaN(h)&&isNaN(l)) continue;
    var k=c.s[i]*U+c.u[i];pts[k]++;
    var mm=Math.min(isNaN(h)?Infinity:h-c.v[i],isNaN(l)?Infinity:c.v[i]-l);if(mm<mg[k]) mg[k]=mm;
    stc[k*NS+c.st[i]]++;dtc[k*ND+c.dt[i]]++;
    if((!isNaN(h)&&c.v[i]>h)||(!isNaN(l)&&c.v[i]<l)) fl[k]++;
  }
  var rm=new Uint8Array(S*U),used={},unknown=[];
  (removals||[]).forEach(function(r,ri){
    var ui=SERIAL_IX[r.serial];
    if(ui===undefined) return;
    for(var s=0;s<S;s++){
      if(!pts[s*U+ui]) continue;
      var sl=META.slices[s].dims,ok=true;
      for(var kk in (r.slice||{})) if(String(sl[kk])!==String(r.slice[kk])){ok=false;break;}
      if(ok){rm[s*U+ui]=1;used[ri]=1;}
    }
  });
  (removals||[]).forEach(function(r,ri){if(!used[ri]) unknown.push(r);});
  function tally(us){
    var n=us.length,k=0,p=0,pf=0,fu=[];
    us.forEach(function(x){if(x.fails===0)k++;else fu.push(META.serials[x.u]);p+=x.pts;pf+=x.fails;});
    fu.sort();
    var ci=n?cp(k,n,META.confidence):[null,null];
    return {units:n,units_fail:n-k,unit_yield:n?k/n:null,ci:ci,points:p,points_fail:pf,point_yield:p?1-pf/p:null,fail_units:fu};
  }
  var slices=[],removedTotal=0;
  for(var s=0;s<S;s++){
    var us=[],cl=[];
    for(var u=0;u<U;u++){var k2=s*U+u;if(!pts[k2]) continue;var x={u:u,pts:pts[k2],fails:fl[k2],rm:rm[k2],mg:mg[k2],st:META.stations[modeIx(stc,k2,NS)],dt:META.dates[modeIx(dtc,k2,ND)]};us.push(x);if(!x.rm) cl.push(x);else removedTotal++;}
    if(!us.length) continue;
    var coll=tally(us),clean=tally(cl),inc=clean.units<META.min_units;
    slices.push({sid:s,slice:META.slices[s].dims,key:META.slices[s].key,collected:coll,cleaned:clean,n_removed:coll.units-clean.units,inconclusive:inc,
      reason:inc?(clean.units+' scored unit(s), fewer than the '+META.min_units+' needed for a conclusion'):'',units:us});
  }
  return {basis:e.basis,slices:slices,unknown_removals:unknown,totals:{slices:slices.length,inconclusive:slices.filter(function(x){return x.inconclusive;}).length,removed:removedTotal}};
}

/* ---- decisions (formats / recommend.merge_decisions) ---- */
function dkey(d){return d.serial+'|'+slKey(d.slice);}
function mergeDecisions(old,fresh){
  var f={};fresh.forEach(function(r){f[dkey(r)]=r;});
  var out=[],seen={},rep={added:0,refreshed:0,dropped:0,preserved:0,changed:[],stale:[]};
  old.forEach(function(d){
    var k=dkey(d),r=f[k];seen[k]=1;
    if(d.approved===true||d.source==='manual'){
      out.push(d);rep.preserved++;
      if(r&&r.action!==d.action) rep.changed.push({serial:d.serial,slice:d.slice,kept:d.action,now_recommended:r.action});
      else if(!r&&d.approved===true&&d.source==='recommended') rep.stale.push({serial:d.serial,slice:d.slice,action:d.action});
    } else if(r){out.push(JSON.parse(JSON.stringify(r)));rep.refreshed++;}
    else rep.dropped++;
  });
  fresh.forEach(function(r){if(!seen[dkey(r)]){out.push(JSON.parse(JSON.stringify(r)));rep.added++;}});
  return {decisions:out,report:rep};
}
function removals(){return decisions.filter(function(d){return d.action==='remove'&&d.approved===true;}).map(function(d){return {serial:d.serial,slice:d.slice};});}

/* ---- sanity checks (padb_assess.sanity) ---- */
var SAN={alpha:0.05,minRemoved:3,nbins:12};
function flatUnits(ev){var o=[];ev.slices.forEach(function(s){s.units.forEach(function(x){o.push({serial:META.serials[x.u],key:s.key,slice:s.slice,removed:!!x.rm,margin:x.mg,station:x.st,date:x.dt});});});return o;}
function lC(n,k){return lfact(n)-lfact(k)-lfact(n-k);}
function hyperSf(k,N,K,n){var s=0,top=Math.min(n,K);for(var i=Math.max(k,n-(N-K));i<=top;i++) s+=Math.exp(lC(K,i)+lC(N-K,n-i)-lC(N,n));return Math.min(1,s);}
function sanAttrs(units){
  var c=[['Station',function(u){return u.station;}],['Date',function(u){return u.date;}]];
  META.slice_dims.forEach(function(d){c.push(['Slice: '+d,function(u){return u.slice[d]===undefined?'':u.slice[d];}]);});
  return c.filter(function(a){var seen={},n=0;units.forEach(function(u){var v=a[1](u);if(!Object.prototype.hasOwnProperty.call(seen,v)){seen[v]=1;n++;}});return n>=2;});
}
function concentration(units){
  var N=units.length,rem=units.filter(function(u){return u.removed;}),n=rem.length,rows=[];
  if(n) sanAttrs(units).forEach(function(a){
    var vals=[];units.forEach(function(u){var v=a[1](u);if(vals.indexOf(v)<0) vals.push(v);});vals.sort();
    vals.forEach(function(v){var K=0,k=0;units.forEach(function(u){if(a[1](u)===v){K++;if(u.removed) k++;}});
      var p=k>0?hyperSf(k,N,K,n):1,flag=n>=SAN.minRemoved&&k>=SAN.minRemoved&&p<=SAN.alpha&&(k/n)>(K/N);
      rows.push({attr:a[0],value:v,removed:k,all:K,share_removed:k/n,share_all:K/N,p:p,flag:flag});});});
  return {removed:n,total:N,rows:rows,flags:rows.filter(function(r){return r.flag;})};
}
function distStats(vals){
  if(!vals.length) return {n:0,mean:null,median:null,min:null,max:null};
  var s=vals.slice().sort(function(a,b){return a-b;}),n=s.length,med=(n%2)?s[(n-1)/2]:(s[n/2-1]+s[n/2])/2,tot=0;
  vals.forEach(function(v){tot+=v;});
  return {n:n,mean:tot/n,median:med,min:s[0],max:s[n-1]};
}
function distribution(units,key){
  var us=units.filter(function(u){return (key===null||key===undefined||u.key===key)&&isFinite(u.margin);});
  if(!us.length) return null;
  var ms=us.map(function(u){return u.margin;}),lo=Math.min.apply(null,ms),hi=Math.max.apply(null,ms),nb=SAN.nbins;
  if(hi===lo) hi=lo+1;
  var w=(hi-lo)/nb,edges=[];for(var i=0;i<=nb;i++) edges.push(lo+i*w);edges[nb]=hi;
  function counts(v){var c=[];for(var j=0;j<nb;j++) c.push(0);v.forEach(function(x){var b=0;while(b+1<nb&&x>=edges[b+1]) b++;c[b]++;});return c;}
  var kept=us.filter(function(u){return !u.removed;}).map(function(u){return u.margin;}),gone=us.filter(function(u){return u.removed;}).map(function(u){return u.margin;});
  return {edges:edges,kept:counts(kept),removed:counts(gone),stats:{kept:distStats(kept),removed:distStats(gone),all:distStats(ms)}};
}
function vState(inc,yv,target){return inc?'inconclusive':((yv!==null&&yv>=target)?'meets':'below');}
function flips(ev,target){
  var out=[];
  ev.slices.forEach(function(s){
    var c=s.collected,k=s.cleaned;
    var b=vState(c.units<META.min_units,c.units?c.unit_yield:null,target),a=vState(s.inconclusive,k.units?k.unit_yield:null,target);
    if(b!==a) out.push({key:s.key,slice:s.slice,before:b,after:a,yield_before:c.unit_yield,yield_after:k.unit_yield});
  });
  return out;
}
function multiRemoved(units){
  var per={};units.forEach(function(u){var r=per[u.serial]||(per[u.serial]=[0,0]);r[1]++;if(u.removed) r[0]++;});
  var rows=Object.keys(per).filter(function(k){return per[k][0]>=2;}).map(function(k){return {serial:k,removed_slices:per[k][0],slices:per[k][1],all:per[k][0]===per[k][1]};});
  rows.sort(function(a,b){return (b.removed_slices-a.removed_slices)||(a.serial<b.serial?-1:(a.serial>b.serial?1:0));});
  return rows;
}
function sanityNow(){
  if(!lastEval) return null;
  var units=flatUnits(lastEval);
  return {concentration:concentration(units),distribution:distribution(units,selKey),flips:flips(lastEval,targetPct/100),multi:multiRemoved(units)};
}

/* ---- sample size (padb_assess.samplesize) ---- */
var NMAX=100000,KTAB_N=500,BOOT_B=2000,BOOT_SEED=12345,ssIn={nt:'',ap:'',af:'',ls:'',lk:''};
function nZeroFail(C,R){var n=Math.max(1,Math.floor(Math.log(1-C)/Math.log(R)));while(Math.pow(R,n)>1-C) n++;while(n>1&&Math.pow(R,n-1)<=1-C) n--;return n;}
function nBinomial(f,n0,C,target){
  if(!(target>0&&target<1)) return null;
  var p=1-target,lim=1-C;
  function ok(n){return binCdf(f,n,p)<=lim;}
  var lo=Math.max(n0,f,1);if(ok(lo)) return lo;
  var hi=lo;
  while(!ok(hi)){hi=hi*2;if(hi>NMAX){if(!ok(NMAX)) return null;hi=NMAX;break;}}
  while(hi-lo>1){var mid=Math.floor((lo+hi)/2);if(ok(mid)) hi=mid;else lo=mid;}
  return hi;
}
function meanSd(v){var n=v.length,t=0,i;for(i=0;i<n;i++) t+=v[i];var m=t/n,ss=0;for(i=0;i<n;i++) ss+=(v[i]-m)*(v[i]-m);return [m,(n>1?Math.sqrt(ss/(n-1)):0)];}
function nMargin(mean,sd){
  if(mean===null||sd===null||!isFinite(mean)||!isFinite(sd)) return {status:'nodata',n:null};
  if(mean<0||(sd===0&&mean<=0)) return {status:'unreachable',n:null};
  if(sd===0) return {status:'reachable',n:2};
  if(mean/sd<=META.z_rel) return {status:'unreachable',n:null};
  for(var i=0;i<META.ktab.length;i++) if(mean-META.ktab[i]*sd>=0) return {status:'reachable',n:i+2};
  return {status:'beyond',n:null};
}
function mulberry32(a){return function(){a|=0;a=a+0x6D2B79F5|0;var t=Math.imul(a^a>>>15,1|a);t=t+Math.imul(t^t>>>7,61|t)^t;return((t^t>>>14)>>>0)/4294967296;};}
function nearestRank(sv,pct){var b=sv.length,i=Math.ceil(pct*b/100)-1;return sv[Math.max(0,Math.min(b-1,i))];}
function bootstrapMargin(margins,nt){
  var vals=margins.slice().sort(function(a,b){return a-b;}),n=vals.length,k=META.ktab[nt-2],rnd=mulberry32(BOOT_SEED),bounds=[];
  for(var b=0;b<BOOT_B;b++){var sm=[];for(var j=0;j<nt;j++) sm.push(vals[Math.floor(rnd()*n)]);var ms=meanSd(sm);bounds.push(ms[0]-k*ms[1]);}
  bounds.sort(function(a,b){return a-b;});
  var pd=0;bounds.forEach(function(x){if(x>=0) pd++;});
  return {p5:nearestRank(bounds,5),p50:nearestRank(bounds,50),p95:nearestRank(bounds,95),p_demonstrate:pd/BOOT_B};
}
function binPpf(q,n,p){
  if(p<=0) return 0; if(p>=1) return n;
  var lp=Math.log(p),lq=Math.log(1-p),c=0;
  for(var j=0;j<=n;j++){c+=Math.exp(lC(n,j)+j*lp+(n-j)*lq);if(c>=q) return j;}
  return n;
}
function yieldProjection(kp,n,nt){var p=kp/n;return {p5:binPpf(0.05,nt,p)/nt,p50:binPpf(0.50,nt,p)/nt,p95:binPpf(0.95,nt,p)/nt};}
function whatIf(kp,n,ap,af){var k2=kp+ap,n2=n+ap+af;return {units:n2,pass:k2,yield:n2?k2/n2:null,ci:n2?cp(k2,n2,META.confidence):[null,null]};}
function planNow(){
  if(!lastEval) return null;
  var C=META.confidence,R=META.reliability,target=targetPct/100,nz=nZeroFail(C,R),rows=[];
  var nt=parseInt(ssIn.nt,10);if(!(nt>=2&&nt<=KTAB_N)) nt=0;
  var ap0=Math.max(0,parseInt(ssIn.ap,10)||0),af0=Math.max(0,parseInt(ssIn.af,10)||0),lk=Math.max(0,parseInt(ssIn.lk,10)||0),ls=(ssIn.ls||'').trim();
  lastEval.slices.forEach(function(s){
    var cl=s.units.filter(function(x){return !x.rm;}),n=cl.length;
    if(!n) return;
    var f=cl.filter(function(x){return x.fails>0;}).length,kp=n-f,ci=cp(kp,n,C),nb=nBinomial(f,n,C,target);
    var ms=cl.map(function(x){return x.mg;}).filter(function(v){return isFinite(v);}).sort(function(a,b){return a-b;});
    var msd=ms.length>=2?meanSd(ms):[null,null];
    var row={key:s.key,slice:s.slice,n:n,n_collected:s.units.length,fails:f,yield:kp/n,ci:ci,inconclusive:n<META.min_units,
      zero_fail:{n:nz,applies:f===0,more:f===0?Math.max(0,nz-n):null},binomial:{n:nb,more:nb===null?null:nb-n},
      margin:null,projection:null,what_if:null};
    var nm=nMargin(msd[0],msd[1]);row.margin={status:nm.status,n:nm.n,mean:msd[0],s:msd[1],n_units:ms.length};
    if(nt){row.projection={n_target:nt,yield:yieldProjection(kp,n,nt),margin:(ms.length>=2)?bootstrapMargin(ms,nt):null};}
    var ap=ap0,af=af0;
    if(ls&&lk){var mine=cl.filter(function(x){return META.serials[x.u]===ls;});if(mine.length){if(mine[0].fails===0) ap+=lk;else af+=lk;}}
    if(ap||af) row.what_if=whatIf(kp,n,ap,af);
    rows.push(row);
  });
  var order=rows.map(function(_,i){return i;});
  order.sort(function(a,b){
    var ra=rows[a],rb=rows[b],na=ra.binomial.more!==null?1:0,nb2=rb.binomial.more!==null?1:0;
    if(na!==nb2) return na-nb2;
    var ma=-(ra.binomial.more||0),mb=-(rb.binomial.more||0);if(ma!==mb) return ma-mb;
    var wa=-(ra.ci[1]-ra.ci[0]),wb=-(rb.ci[1]-rb.ci[0]);if(wa!==wb) return wa-wb;
    return a-b;});
  order.forEach(function(i,r){rows[i].priority=r+1;});
  return {confidence:C,reliability:R,target_yield:target,zero_fail_n:nz,slices:rows,limiting:rows.length?rows[order[0]].key:null};
}

/* ---- process capability (padb_assess.capability) ---- */
var capIn={t:''};
function capTarget(){var v=parseFloat(capIn.t);return (isFinite(v)&&v>0)?v:META.cpk_target;}
function cmpNum(a,b){return a<b?-1:(a>b?1:0);}
function cpkValue(m,s){if(s>0) return m/(3*s);return m>0?Infinity:(m<0?-Infinity:0);}
function capIdx(h,upper){return Math.ceil(BOOT_B*(upper?100+h:100-h)/200)-1;}
function bootstrapCpk(margins,C){
  var vals=margins.slice().sort(cmpNum),n=vals.length,rnd=mulberry32(BOOT_SEED),out=[];
  for(var b=0;b<BOOT_B;b++){var sm=[];for(var j=0;j<n;j++) sm.push(vals[Math.floor(rnd()*n)]);var ms=meanSd(sm);out.push(cpkValue(ms[0],ms[1]));}
  out.sort(cmpNum);
  var h=Math.floor(100*C+0.5),il=Math.max(0,Math.min(BOOT_B-1,capIdx(h,false))),iu=Math.max(0,Math.min(BOOT_B-1,capIdx(h,true)));
  return {lo:out[il],hi:out[iu]};
}
function capVerdict(cpk,lo,target,status){
  if(status!=='ok') return status;
  if(lo!==null&&lo>=target) return 'capable';
  if(cpk>=target) return 'not_demonstrated';
  return 'below';
}
function capNow(){
  if(!lastEval) return null;
  var C=META.confidence,target=capTarget(),rows=[];
  lastEval.slices.forEach(function(s){
    var cl=s.units.filter(function(x){return !x.rm;}),n=cl.length;
    if(!n) return;
    var ms=cl.map(function(x){return x.mg;}).filter(function(v){return isFinite(v);}).sort(cmpNum);
    var row={key:s.key,slice:s.slice,n:n,n_collected:s.units.length,n_units:ms.length,mean:null,s:null,cpk:null,lo:null,hi:null,status:'ok',inconclusive:n<META.min_units};
    if(ms.length<2) row.status='nodata';
    else{
      var m=meanSd(ms);row.mean=m[0];row.s=m[1];
      if(m[1]===0) row.status='zero_spread';
      else{row.cpk=cpkValue(m[0],m[1]);var b=bootstrapCpk(ms,C);row.lo=b.lo;row.hi=b.hi;}
    }
    row.verdict=capVerdict(row.cpk,row.lo,target,row.status);
    rows.push(row);
  });
  return {confidence:C,target:target,slices:rows};
}

/* ---- spec suggester (padb_assess.suggest) ---- */
var sgIn={g:'',s:''};
function cpLower(k,n,C){if(n<=0) return null;if(k===0) return 0;return bis(function(p){return (1-binCdf(k-1,n,p))>=(1-C);},0,1);}
function kRequired(n,C,target){
  if(n<1||cpLower(n,n,C)<target-1e-12) return null;
  var lo=1,hi=n;
  while(lo<hi){var mid=Math.floor((lo+hi)/2);if(cpLower(mid,n,C)>=target-1e-12) hi=mid; else lo=mid+1;}
  return lo;
}
function quot(x,st){var q=x/st,r=Math.floor(q+0.5);return Math.abs(q-r)<=1e-9?r:q;}
function roundUp(x,st){return Math.ceil(quot(x,st))*st;}
function roundDown(x,st){return Math.floor(quot(x,st))*st;}
function uniformValue(mn,mx){if(mn===Infinity) return null;return (mx-mn)<=1e-9*Math.max(1,Math.abs(mx))?mn:null;}
function passesAt(units,dh,dl){var k=0;units.forEach(function(u){if(u[0]+(dh===null?0:dh)>=0&&u[1]+(dl===null?0:dl)>=0) k++;});return k;}
function sgGuard(){var t=String(sgIn.g).trim();if(t==='') return META.suggest_guard;var v=Number(t);if(!isFinite(v)||v<0) throw new Error('guard must be a number >= 0');return v;}
function sgStep(){var t=String(sgIn.s).trim();if(t==='') return META.suggest_step;var v=Number(t);if(!isFinite(v)||v<=0) throw new Error('rounding step must be a number > 0');return v;}
function suggestNow(){
  if(!lastEval) return null;
  var C=META.confidence,target=targetPct/100,guard=sgGuard(),step=sgStep(),sc=scen[curName];
  var c=cols(),e=effLimits(sc),tot=uncTotal(sc.uncertainty);
  var rm={};lastEval.slices.forEach(function(s){s.units.forEach(function(x){if(x.rm) rm[s.sid*U+x.u]=1;});});
  var umh={},uml={},sp={};
  for(var i=0;i<N;i++){
    var h=e.hi[i],l=e.lo[i];
    if(isNaN(h)&&isNaN(l)) continue;
    var k=c.s[i]*U+c.u[i];
    if(rm[k]) continue;
    var mh=isNaN(h)?Infinity:h-c.v[i],ml=isNaN(l)?Infinity:c.v[i]-l;
    if(!(k in umh)){umh[k]=Infinity;uml[k]=Infinity;}
    if(mh<umh[k]) umh[k]=mh;
    if(ml<uml[k]) uml[k]=ml;
    var s0=c.s[i],o=sp[s0]||(sp[s0]={hmn:Infinity,hmx:-Infinity,lmn:Infinity,lmx:-Infinity});
    if(!isNaN(h)){var sh=h+(tot===null?(isNaN(c.uh[i])?0:c.uh[i]):tot);if(sh<o.hmn)o.hmn=sh;if(sh>o.hmx)o.hmx=sh;}
    if(!isNaN(l)){var sl=l-(tot===null?(isNaN(c.ul[i])?0:c.ul[i]):tot);if(sl<o.lmn)o.lmn=sl;if(sl>o.lmx)o.lmx=sl;}
  }
  var byS={};
  Object.keys(umh).forEach(function(k){var s0=Math.floor(Number(k)/U);(byS[s0]||(byS[s0]=[])).push([umh[k],uml[k]]);});
  var zf=nZeroFail(C,target),rows=[];
  lastEval.slices.forEach(function(s){
    var all=byS[s.sid];if(!all) return;
    var units=all.filter(function(u){return isFinite(Math.min(u[0],u[1]));}),n=units.length;
    var hasHi=units.some(function(u){return isFinite(u[0]);}),hasLo=units.some(function(u){return isFinite(u[1]);}),o=sp[s.sid];
    var row={key:s.key,slice:s.slice,n:n,status:'ok',inconclusive:n<META.min_units,k_required:null,has_hi:hasHi,has_lo:hasLo,
      spec_hi:hasHi?uniformValue(o.hmn,o.hmx):null,spec_lo:hasLo?uniformValue(o.lmn,o.lmx):null,zero_fail_n:zf,
      shift_tight:null,shift_guarded:null,shift_hi:null,shift_lo:null,shift_final:null,
      spec_tight_hi:null,spec_tight_lo:null,spec_final_hi:null,spec_final_lo:null,
      k_now:null,k_tight:null,k_final:null,lower_now:null,lower_tight:null,lower_final:null};
    rows.push(row);
    if(n===0){row.status='nodata';return;}
    row.k_now=passesAt(units,0,0);row.lower_now=cpLower(row.k_now,n,C);
    var kq=kRequired(n,C,target);
    if(kq===null){row.status='needs_units';return;}
    row.k_required=kq;
    var ms=units.map(function(u){return Math.min(u[0],u[1]);}).sort(function(a,b){return b-a;});
    var d0=-ms[kq-1],d1=d0+guard;
    row.shift_tight=d0;row.shift_guarded=d1;
    var dh=null,dl=null;
    if(hasHi){dh=(row.spec_hi!==null&&step)?roundUp(row.spec_hi+d1,step)-row.spec_hi:(step?roundUp(d1,step):d1);}
    if(hasLo){dl=(row.spec_lo!==null&&step)?row.spec_lo-roundDown(row.spec_lo-d1,step):(step?roundUp(d1,step):d1);}
    row.shift_hi=dh;row.shift_lo=dl;
    row.shift_final=Math.max.apply(null,[dh,dl].filter(function(x){return x!==null;}));
    if(row.spec_hi!==null){row.spec_tight_hi=row.spec_hi+d0;row.spec_final_hi=row.spec_hi+dh;}
    if(row.spec_lo!==null){row.spec_tight_lo=row.spec_lo-d0;row.spec_final_lo=row.spec_lo-dl;}
    row.k_tight=passesAt(units,hasHi?d0:null,hasLo?d0:null);
    row.k_final=passesAt(units,dh,dl);
    row.lower_tight=cpLower(row.k_tight,n,C);row.lower_final=cpLower(row.k_final,n,C);
  });
  var ok=rows.filter(function(r){return r.status==='ok'&&!r.inconclusive;}),overall=null;
  if(ok.length){var best=ok[0];for(var q=1;q<ok.length;q++) if(ok[q].shift_final>best.shift_final) best=ok[q];overall={shift:best.shift_final,key:best.key,slices:ok.length};}
  return {confidence:C,target_yield:target,guard:guard,step:step,slices:rows,overall:overall};
}

/* ---- normality of unit worst margins (a port of normality.py; the page never imports it) ---- */
var NORM={alpha:0.05,lowN:20};
var _qcache={};
function ppfStd(p){var lo=-40,hi=40,i;for(i=0;i<80;i++){var mid=(lo+hi)/2;if(0.5*erfc(-mid/Math.SQRT2)<p) lo=mid;else hi=mid;}return (lo+hi)/2;}
function blomQ(n){if(!_qcache[n]){var q=[],i;for(i=0;i<n;i++) q.push(ppfStd((i+1-0.375)/(n+0.25)));_qcache[n]=q;}return _qcache[n];}
function swPoly(c,x){var r=c[0];if(c.length>1){var p=x*c[c.length-1];for(var j=c.length-2;j>0;j--) p=(p+c[j])*x;r+=p;}return r;}
function swCoef(n){
  var nn2=Math.floor(n/2),a=[],i;
  if(n===3){a=[Math.sqrt(0.5)];}
  else{
    var q=blomQ(n),m=q.slice(0,nn2),s2=0;
    for(i=0;i<nn2;i++) s2+=m[i]*m[i];
    s2*=2;var ss=Math.sqrt(s2),rsn=1/Math.sqrt(n);
    var a1=swPoly([0,0.221157,-0.147981,-2.07119,4.434685,-2.706056],rsn)-m[0]/ss,i1,fac;
    if(n>5){
      i1=2;var a2=-m[1]/ss+swPoly([0,0.042981,-0.293762,-1.752461,5.682633,-3.582633],rsn);
      fac=Math.sqrt((s2-2*m[0]*m[0]-2*m[1]*m[1])/(1-2*a1*a1-2*a2*a2));a[1]=a2;
    }else{i1=1;fac=Math.sqrt((s2-2*m[0]*m[0])/(1-2*a1*a1));}
    a[0]=a1;
    for(i=i1;i<nn2;i++) a[i]=-m[i]/fac;
  }
  return a;
}
function shapiroWilk(sorted){
  var n=sorted.length,a=swCoef(n),nn2=Math.floor(n/2),i,t=0,mean=0,ssx=0;
  for(i=0;i<nn2;i++) t+=a[i]*(sorted[n-1-i]-sorted[i]);
  for(i=0;i<n;i++) mean+=sorted[i];
  mean/=n;for(i=0;i<n;i++) ssx+=(sorted[i]-mean)*(sorted[i]-mean);
  var ssa=0;for(i=0;i<nn2;i++) ssa+=2*a[i]*a[i];
  var w=t*t/(ssa*ssx),w1=1-w,pw;
  if(n===3){pw=6/Math.PI*(Math.asin(Math.sqrt(w))-Math.asin(Math.sqrt(0.75)));if(pw<0) pw=0;return {W:w,p:pw};}
  var y=Math.log(w1),xx=Math.log(n),mu,sg;
  if(n<=11){
    var gm=swPoly([-2.273,0.459],n);
    if(y>=gm) return {W:w,p:1e-99};
    y=-Math.log(gm-y);mu=swPoly([0.544,-0.39978,0.025054,-6.714e-4],n);sg=Math.exp(swPoly([1.3822,-0.77857,0.062767,-0.0020322],n));
  }else{mu=swPoly([-1.5861,-0.31082,-0.083751,0.0038915],xx);sg=Math.exp(swPoly([-0.4803,-0.082676,0.0030302],xx));}
  return {W:w,p:0.5*erfc((y-mu)/sg/Math.SQRT2)};
}
function normDescribe(margins){
  var v=margins.filter(function(m){return m!==null&&m!==undefined&&isFinite(m);}).sort(cmpNum),n=v.length;
  var o={n:n,W:null,p:null,skew:null,kurt:null,verdict:'too_few'};
  if(n<3) return o;
  if(v[0]===v[n-1]){o.verdict='zero_spread';return o;}
  var sw=shapiroWilk(v);o.W=sw.W;o.p=sw.p;
  var mean=0,i;for(i=0;i<n;i++) mean+=v[i];mean/=n;
  var m2=0,m3=0,m4=0;for(i=0;i<n;i++){var d=v[i]-mean;m2+=d*d;m3+=d*d*d;m4+=d*d*d*d;}
  m2/=n;m3/=n;m4/=n;
  o.skew=Math.sqrt((n-1)*n)/(n-2)*(m3/Math.pow(m2,1.5));
  if(n>=4) o.kurt=1/(n-2)/(n-3)*((n*n-1)*m4/(m2*m2)-3*(n-1)*(n-1));
  o.verdict=o.p<NORM.alpha?'not_normal':'no_evidence_against';
  return o;
}
function normQQ(margins){
  var v=margins.filter(function(m){return m!==null&&m!==undefined&&isFinite(m);}).sort(cmpNum),q=blomQ(v.length);
  return v.map(function(y,i){return [q[i],y];});
}
function normNow(){
  if(!lastEval) return null;
  var rows=[];
  lastEval.slices.forEach(function(s){
    var km=s.units.filter(function(x){return !x.rm;}).map(function(x){return x.mg;}),am=s.units.map(function(x){return x.mg;});
    var kept=normDescribe(km),all=normDescribe(am),decided=['no_evidence_against','not_normal'];
    var flips=decided.indexOf(kept.verdict)>=0&&decided.indexOf(all.verdict)>=0&&kept.verdict!==all.verdict,removed=all.n-kept.n,notes=[];
    if(kept.n<NORM.lowN) notes.push('low power: '+kept.n+' unit(s), under '+NORM.lowN+'; a normal-looking result is weak evidence');
    if(flips) notes.push('verdict differs with the '+removed+' removed unit(s) included');
    rows.push({key:s.key,slice:s.slice,kept:kept,all:all,removed:removed,flips:flips,note:notes.join('; '),qq:normQQ(km)});
  });
  return {alpha:NORM.alpha,rows:rows};
}
function roundEven(x){var f=Math.floor(x),d=x-f;if(d<0.5) return f;if(d>0.5) return f+1;return f%2===0?f:f+1;}
function qqSvg(pts){
  if(pts.length<3) return '';
  var size=110,pad=10,xs=pts.map(function(p){return p[0];}),ys=pts.map(function(p){return p[1];});
  var x0=Math.min.apply(null,xs),x1=Math.max.apply(null,xs),y0=Math.min.apply(null,ys),y1=Math.max.apply(null,ys);
  if(y1===y0) return '';
  function sx(x){return pad+(x-x0)/(x1-x0)*(size-2*pad);}
  function sy(y){return size-pad-(y-y0)/(y1-y0)*(size-2*pad);}
  var n=pts.length,q1=pts[Math.floor(0.25*(n-1))],q3=pts[roundEven(0.75*(n-1))],ln='';
  if(q3[0]>q1[0]){var m=(q3[1]-q1[1])/(q3[0]-q1[0]);ln='<line x1="'+sx(x0).toFixed(1)+'" y1="'+sy(q1[1]+m*(x0-q1[0])).toFixed(1)+'" x2="'+sx(x1).toFixed(1)+'" y2="'+sy(q1[1]+m*(x1-q1[0])).toFixed(1)+'" stroke="#c00" stroke-width="1"/>';}
  var d=pts.map(function(p){return '<circle cx="'+sx(p[0]).toFixed(1)+'" cy="'+sy(p[1]).toFixed(1)+'" r="2" fill="#036"/>';}).join('');
  return '<svg class="qq" width="'+size+'" height="'+size+'" viewBox="0 0 '+size+' '+size+'"><rect width="'+size+'" height="'+size+'" fill="none" stroke="#999"/>'+ln+d+'</svg>';
}

/* ---- drift / stability (padb_assess.drift) ---- */
var DRIFT={alpha:0.05,minFails:3,minDates:3,minTrendUnits:4};
function erfc(x){
  var ax=Math.abs(x),r;
  if(ax<2){var t=ax,s=ax,k=0;while(k<80){k++;t*=-ax*ax/k;s+=t/(2*k+1);if(Math.abs(t)<1e-18) break;}r=1-2/Math.sqrt(Math.PI)*s;}
  else{var f=ax;for(var q=300;q>=1;q--) f=ax+(q/2)/f;r=Math.exp(-ax*ax)/Math.sqrt(Math.PI)/f;}
  return x<0?2-r:r;
}
function dcmp(a,b){return (b>a)-(b<a);}
function tieTerms(vals){
  var cnt={},a=0,b=0,c=0,d=0;
  vals.forEach(function(v){var k=(typeof v)+':'+v;cnt[k]=(cnt[k]||0)+1;});
  Object.keys(cnt).forEach(function(k){var t=cnt[k];a+=t*(t-1)/2;b+=t*(t-1)*(2*t+5);c+=t*(t-1)*(t-2);d+=t*(t-1);});
  return [a,b,c,d];
}
function kendallTau(xs,ys){
  var n=xs.length,S=0,i,j;
  for(i=0;i<n;i++) for(j=i+1;j<n;j++) S+=dcmp(xs[i],xs[j])*dcmp(ys[i],ys[j]);
  var n0=n*(n-1)/2,tx=tieTerms(xs),ty=tieTerms(ys),out={n:n,S:S,tau:null,z:null,p:null,status:'ok'};
  if(n<2||n0-tx[0]===0||n0-ty[0]===0){out.status='constant';return out;}
  out.tau=S/Math.sqrt((n0-tx[0])*(n0-ty[0]));
  var v=(n*(n-1)*(2*n+5)-tx[1]-ty[1])/18;
  if(n>2) v+=(tx[2]*ty[2])/(9*n*(n-1)*(n-2));
  v+=(tx[3]*ty[3])/(2*n*(n-1));
  if(!(v>0)){out.status='constant';return out;}
  out.z=S/Math.sqrt(v);out.p=erfc(Math.abs(out.z)/Math.SQRT2);
  return out;
}
function driftConc(us,get,failsTotal,al){
  var vals=[];us.forEach(function(u){var v=get(u);if(v!==''&&vals.indexOf(v)<0) vals.push(v);});
  vals.sort();
  if(vals.length<2) return [];
  var N=us.length,rows=[];
  vals.forEach(function(v){
    var K=0,k=0;us.forEach(function(u){if(get(u)===v){K++;if(!u.passed) k++;}});
    var p=k>0?hyperSf(k,N,K,failsTotal):1;
    var flag=failsTotal>=DRIFT.minFails&&k>=DRIFT.minFails&&p<=al&&(k/failsTotal)>(K/N);
    rows.push({value:v,units:K,fails:k,p:p,flag:flag});
  });
  return rows;
}
function driftCore(slices,mu,alpha){
  var al=(alpha===undefined||alpha===null)?DRIFT.alpha:alpha,mn=(mu===undefined||mu===null)?META.min_units:mu;
  var rows=[],tests=0;
  slices.forEach(function(s){
    var us=s.units;
    if(!us.length) return;
    var n=us.length,dated=us.filter(function(u){return u.date!=='';}),dset=[],sset=[];
    dated.forEach(function(u){if(dset.indexOf(u.date)<0) dset.push(u.date);});dset.sort();
    us.forEach(function(u){if(u.station!==''&&sset.indexOf(u.station)<0) sset.push(u.station);});
    var fails=us.filter(function(u){return !u.passed;});
    var row={key:s.key,slice:s.slice,n:n,inconclusive:n<mn,dates:dset.length,stations:sset.length,
      date_first:dset.length?dset[0]:null,date_last:dset.length?dset[dset.length-1]:null,fails:fails.length,
      tau:null,z:null,p:null,trend:null,trend_status:'not_testable',station_rows:[],date_rows:[],newest_fails:0,fail_units:[],signals:[]};
    if(dated.length>=DRIFT.minTrendUnits&&dset.length>=DRIFT.minDates){
      var kd=kendallTau(dated.map(function(u){return u.date;}),dated.map(function(u){return u.margin;}));
      row.trend_status=kd.status;
      if(kd.status==='ok'){
        if(!row.inconclusive) tests++;
        row.tau=kd.tau;row.z=kd.z;row.p=kd.p;
        if(kd.p<=al&&!row.inconclusive) row.trend=kd.tau<0?'worse':'better';
      }
    }
    row.station_rows=driftConc(us,function(u){return u.station;},fails.length,al);
    row.date_rows=driftConc(dated,function(u){return u.date;},dated.filter(function(u){return !u.passed;}).length,al);
    if(fails.length>=DRIFT.minFails&&!row.inconclusive) tests+=(row.station_rows.length?1:0)+(row.date_rows.length?1:0);
    var fst={};row.station_rows.forEach(function(r){if(r.flag) fst[r.value]=1;});
    var newest=dset.length?dset[dset.length-1]:null;
    fails.slice().sort(function(a,b){return a.serial<b.serial?-1:(a.serial>b.serial?1:0);}).forEach(function(u){
      var on=newest!==null&&u.date===newest&&dset.length>=2;
      if(on) row.newest_fails++;
      row.fail_units.push({serial:u.serial,date:u.date,station:u.station,margin:u.margin,newest:on,flagged_station:!!fst[u.station]});
    });
    if(row.trend) row.signals.push('trend');
    if(!row.inconclusive&&row.station_rows.some(function(r){return r.flag;})) row.signals.push('station');
    if(!row.inconclusive&&row.date_rows.some(function(r){return r.flag;})) row.signals.push('date');
    rows.push(row);
  });
  var flagged=rows.filter(function(r){return r.signals.length;}).length,tested=rows.filter(function(r){return !r.inconclusive;}).length;
  return {alpha:al,min_fails:DRIFT.minFails,min_dates:DRIFT.minDates,slices:rows,summary:{slices:rows.length,tested:tested,flagged:flagged,tests:tests,expected_by_chance:al*tests}};
}
function driftNow(){
  if(!lastEval) return null;
  return driftCore(lastEval.slices.map(function(s){return {key:s.key,slice:s.slice,units:s.units.map(function(x){return {serial:META.serials[x.u],passed:x.fails===0,margin:x.mg,station:x.st,date:x.dt};})};}));
}

/* ---- gondor evidence (padb_assess.evidence): annotate only ---- */
function evNorm(s){return String(s).trim().toUpperCase();}
function evFlagged(slices){
  var by={},order=[];
  slices.forEach(function(s){
    var lab=slLabel(s.slice);
    s.units.forEach(function(x){
      if(x.passed) return;
      var d=by[x.serial];
      if(!d){d=by[x.serial]={serial:x.serial,slices:[],worst_margin:null};order.push(x.serial);}
      if(d.slices.indexOf(lab)<0) d.slices.push(lab);
      if(x.margin!==null&&x.margin!==undefined&&(d.worst_margin===null||x.margin<d.worst_margin)) d.worst_margin=x.margin;
    });
  });
  order.sort(function(a,b){return a<b?-1:(a>b?1:0);});
  return order.map(function(k){return by[k];});
}
function evalCore(slices,ev,model){
  var fl=evFlagged(slices),rows=[],reqs=[];
  fl.forEach(function(f){
    var facts=ev[evNorm(f.serial)]||[];
    rows.push({serial:f.serial,slices:f.slices,worst_margin:f.worst_margin,facts:facts});
    if(!facts.length){
      var safe=/^[A-Za-z0-9_.\-]+$/;
      var cmd=(safe.test(String(f.serial))&&(!model||safe.test(String(model))))?('python -I gondor_named.py '+f.serial+' --list --refresh'+(model?(' --model '+model):'')):null;
      reqs.push({serial:f.serial,why:'fails '+f.slices.length+' slice(s)',slices:f.slices,command:cmd});
    }
  });
  return {rows:rows,requests:reqs};
}
function evidenceNow(){
  if(!lastEval) return null;
  return evalCore(lastEval.slices.map(function(s){return {key:s.key,slice:s.slice,units:s.units.map(function(x){return {serial:META.serials[x.u],passed:x.fails===0,margin:x.mg};})};}),ASSESS_EVIDENCE||{},META.gondor_model);
}
function renderEvidence(){
  var tb=$('ev_tbody');tb.innerHTML='';$('ev_head').innerHTML='';$('ev_req').innerHTML='';
  var ev=evidenceNow();
  if(!ev) return;
  var withf=ev.rows.filter(function(r){return r.facts.length;}).length;
  $('ev_head').innerHTML='<div><b>'+ev.rows.length+' flagged unit'+(ev.rows.length===1?'':'s')+'</b>, '+withf+' with Gondor facts, '+ev.requests.length+' still to look up.</div>';
  ev.rows.forEach(function(r){
    var tr=document.createElement('tr');
    var facts=r.facts.length?r.facts.map(function(f){return '<b>'+esc(f.kind)+'</b>: '+esc(f.text)+(f.date?' <span class="mut">('+esc(f.date)+')</span>':'')+(f.source?' <span class="mut">['+esc(f.source)+']</span>':'');}).join('<br>'):'<span class="mut">none yet</span>';
    tr.innerHTML='<td>'+esc(r.serial)+'</td><td>'+r.slices.map(esc).join('<br>')+'</td><td class="n">'+(r.worst_margin===null?'':Number(r.worst_margin).toFixed(3))+'</td><td>'+facts+'</td>';
    tb.appendChild(tr);
  });
  if(ev.requests.length){
    $('ev_req').innerHTML='<h3>Searches to run in Gondor (not run from this page)</h3><div class="mut">Run a command yourself with the Gondor Results Tool, then put the facts in gondor_evidence.json next to the job and rebuild the report.</div><pre>'+ev.requests.map(function(q){return esc(q.serial)+'  ('+esc(q.why)+')  '+(q.command?esc(q.command):'(no command: serial has unusual characters)');}).join('\n')+'</pre>';
  }
}
/* ---- helpers for the page ---- */
function esc(s){return String(s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');}
function pct(v){return v===null||v===undefined?'n/a':(100*v).toFixed(1)+'%';}
function ci(c){return (c&&c[0]!==null)?' ['+(100*c[0]).toFixed(0)+'-'+(100*c[1]).toFixed(0)+']':'';}
function slLabel(sl){var o=[];META.slice_dims.forEach(function(d){if(sl[d]!==undefined) o.push(d+'='+sl[d]);});return o.join(', ')||'(all)';}
function $(id){return document.getElementById(id);}

/* ---- state persistence (cleared by Reset) ---- */
function save(){
  try{localStorage.setItem(STATE_KEY,JSON.stringify({scen:scen,cur:curName,decisions:decisions,by:byName,edited:edited,recsFor:recsFor,target:targetPct,ss:ssIn,cap:capIn,sg:sgIn}));}catch(e){}
}
function load(){
  try{var o=JSON.parse(localStorage.getItem(STATE_KEY)||'null');if(o&&o.scen&&o.cur&&o.scen[o.cur]){scen=o.scen;curName=o.cur;decisions=o.decisions||[];byName=o.by||'';edited=o.edited||{};recsFor=o.recsFor||null;ssIn=(o.ss&&typeof o.ss==='object')?{nt:o.ss.nt||'',ap:o.ss.ap||'',af:o.ss.af||'',ls:o.ss.ls||'',lk:o.ss.lk||''}:{nt:'',ap:'',af:'',ls:'',lk:''};targetPct=(typeof o.target==='number'&&isFinite(o.target))?o.target:META.target_pct;capIn=(o.cap&&typeof o.cap==='object'&&typeof o.cap.t==='string')?{t:o.cap.t}:{t:''};sgIn=(o.sg&&typeof o.sg==='object'&&typeof o.sg.g==='string'&&typeof o.sg.s==='string')?{g:o.sg.g,s:o.sg.s}:{g:'',s:''};return true;}}catch(e){}
  return false;
}
function initFresh(){
  scen=JSON.parse(JSON.stringify(ASSESS_SCENARIOS));curName=ASSESS_DEFAULT;edited={};byName='';
  decisions=JSON.parse(JSON.stringify(ASSESS_DECISIONS));recsFor=ASSESS_DEFAULT;targetPct=META.target_pct;ssIn={nt:'',ap:'',af:'',ls:'',lk:''};capIn={t:''};sgIn={g:'',s:''};
}

/* ---- scenario bar ---- */
function readScenarioFields(){
  var sc=scen[curName];
  function nv(id){var v=$(id).value;return v===''?null:Number(v);}
  sc.spec_hi=nv('sc_hi');sc.spec_lo=nv('sc_lo');
  var m=$('sc_mode').value;
  if(m==='stored') sc.uncertainty='stored';
  else if(m==='total') sc.uncertainty={mode:'total',value:$('sc_total').value};
  else sc.uncertainty={mode:'split',mu:$('sc_mu').value,denv:$('sc_denv').value,gb:$('sc_gb').value};
  var rg=[];
  Array.prototype.forEach.call(document.querySelectorAll('#sc_ranges tr.rg'),function(tr){
    function g(c){return tr.querySelector('.'+c).value;}
    rg.push({lo:g('rg_lo'),hi:g('rg_hi'),upper:g('rg_up')===''?null:g('rg_up'),lower:g('rg_lw')===''?null:g('rg_lw')});
  });
  sc.ranges=rg;
  edited[curName]=true;
}
function writeScenarioFields(){
  var sc=scen[curName]||{};
  $('sc_hi').value=(sc.spec_hi===null||sc.spec_hi===undefined)?'':sc.spec_hi;
  $('sc_lo').value=(sc.spec_lo===null||sc.spec_lo===undefined)?'':sc.spec_lo;
  var u=sc.uncertainty,m=(u===undefined||u==='stored')?'stored':u.mode;
  $('sc_mode').value=m;
  $('sc_total').value=(m==='total')?u.value:'';
  $('sc_mu').value=(m==='split')?u.mu:'';$('sc_denv').value=(m==='split')?u.denv:'';$('sc_gb').value=(m==='split')?u.gb:'';
  var tb=$('sc_ranges');
  tb.innerHTML='<tr><th>from</th><th>to</th><th>upper spec</th><th>lower spec</th><th></th></tr>';
  (sc.ranges||[]).forEach(function(r,i){addRangeRow(r);});
  syncModeVisibility();
}
function addRangeRow(r){
  var tr=document.createElement('tr');tr.className='rg';
  r=r||{lo:'',hi:'',upper:'',lower:''};
  function cell(c,v){return '<td><input type="number" step="any" class="'+c+'" value="'+esc(v===null||v===undefined?'':v)+'"></td>';}
  tr.innerHTML=cell('rg_lo',r.lo)+cell('rg_hi',r.hi)+cell('rg_up',r.upper)+cell('rg_lw',r.lower)+'<td><button class="rg_del" type="button" title="Remove this range">x</button></td>';
  $('sc_ranges').appendChild(tr);
}
function syncModeVisibility(){
  var m=$('sc_mode').value;
  $('sc_total_w').style.display=(m==='total')?'':'none';
  $('sc_split_w').style.display=(m==='split')?'':'none';
}
function fillScenarioSelect(){
  var s=$('sc_sel');s.innerHTML='';
  Object.keys(scen).forEach(function(n){var o=document.createElement('option');o.value=n;o.textContent=n+(edited[n]?' (edited, not saved to file)':'');s.appendChild(o);});
  s.value=curName;
}

/* ---- rendering ---- */
function render(){
  lastErr='';lastEval=null;
  var sc=scen[curName];
  try{lastEval=evaluate(sc,removals());}catch(e){lastErr=String(e.message||e);}
  $('sc_err').textContent=lastErr;
  $('basis').textContent=lastEval?('Basis: '+lastEval.basis+'. Judged per point against the effective limit (spec - uncertainty); a unit fails a slice if any scored point fails.'):'';
  renderYield();renderUnits();renderRecs();renderNotes();renderSanity();renderSample();renderCap();renderNorm();renderSug();renderDrift();renderEvidence();
  save();
}
function renderYield(){
  var tb=$('yield_tbody');tb.innerHTML='';
  if(!lastEval) return;
  lastEval.slices.forEach(function(s){
    var c=s.collected,k=s.cleaned,d=(s.n_removed&&k.unit_yield!==null&&c.unit_yield!==null)?(k.unit_yield-c.unit_yield):null;
    var tr=document.createElement('tr');tr.className='clk'+(s.inconclusive?' inc':'')+(s.key===selKey?' sel':'');tr.setAttribute('data-key',s.key);
    tr.innerHTML='<td>'+esc(slLabel(s.slice))+'</td><td class="n">'+c.units+(s.n_removed?' &rarr; '+k.units:'')+'</td>'
      +'<td class="n">'+pct(c.unit_yield)+esc(ci(c.ci))+'</td><td class="n">'+(s.n_removed?pct(k.unit_yield)+esc(ci(k.ci)):'<span class="mut">same</span>')+'</td>'
      +'<td class="n">'+(d===null?'':'<span class="'+(d>=0?'up':'down')+'">'+(d>=0?'+':'')+(100*d).toFixed(1)+' pts</span>')+'</td>'
      +'<td class="n">'+pct(c.point_yield)+'</td><td class="n">'+s.n_removed+'</td>'
      +'<td>'+(s.inconclusive?esc(s.reason):'')+'</td>';
    tr.addEventListener('click',function(){selKey=(selKey===s.key)?null:s.key;renderYield();renderUnits();renderSanity();});
    tb.appendChild(tr);
  });
}
function decFor(serial,key){for(var i=0;i<decisions.length;i++) if(decisions[i].serial===serial&&slKey(decisions[i].slice)===key) return decisions[i];return null;}
function renderUnits(){
  var box=$('units_box'),tb=$('units_tbody');tb.innerHTML='';
  var s=lastEval&&lastEval.slices.filter(function(x){return x.key===selKey;})[0];
  box.style.display=s?'':'none';
  if(!s) return;
  $('units_title').textContent='Units in '+slLabel(s.slice);
  s.units.slice().sort(function(a,b){var fa=a.fails>0?0:1,fb=b.fails>0?0:1;if(fa!==fb) return fa-fb;var sa=META.serials[a.u],sb=META.serials[b.u];return sa<sb?-1:(sa>sb?1:0);}).forEach(function(u){
    var ser=META.serials[u.u],d=decFor(ser,s.key);
    var tr=document.createElement('tr');
    tr.innerHTML='<td>'+esc(ser)+'</td><td class="n">'+u.pts+'</td><td class="n">'+u.fails+'</td><td>'+(u.fails?'<span class="down">FAIL</span>':'<span class="up">pass</span>')+'</td>'
      +'<td>'+(u.rm?'removed (approved)':'')+'</td><td>'+(d?'<span class="badge b-'+d.action+'">'+d.action+'</span> '+esc(d.reason||''):'')+'</td>';
    tb.appendChild(tr);
  });
}
function renderRecs(){
  var box=$('recs_body');box.innerHTML='';
  var groups={remove:[],rerun:[],keep:[]};
  decisions.forEach(function(d){(groups[d.action]||(groups[d.action]=[])).push(d);});
  var titles={remove:'Remove (repeatable, unit-specific)',rerun:'Re-run (request new data -- never a removal)',keep:'Keep (flagged for a look)'};
  ['remove','rerun','keep'].forEach(function(a){
    var h='<h3>'+titles[a]+' <span class="mut">('+groups[a].length+')</span></h3>';
    if(!groups[a].length){box.insertAdjacentHTML('beforeend',h+'<div class="mut">none</div>');return;}
    var t='<table class="recs"><tr><th>approve</th><th>unit</th><th>slice</th><th>reason</th><th>evidence</th><th>source</th></tr>';
    groups[a].forEach(function(d){
      var ev=d.evidence||{},bits=[];
      if(ev.fails!==undefined) bits.push(ev.fails+'/'+ev.pts+' pts fail');
      if(ev.z_median!==undefined&&ev.z_median!==null) bits.push('z '+Number(ev.z_median).toFixed(1));
      if(ev.flag) bits.push(ev.flag);
      t+='<tr><td><input type="checkbox" class="rec_ck" data-ser="'+esc(d.serial)+'" data-key="'+esc(slKey(d.slice))+'"'+(d.approved?' checked':'')+'></td><td>'+esc(d.serial)+'</td><td>'+esc(slLabel(d.slice))+'</td><td>'+esc(d.reason||'')+'</td><td class="mut">'+esc(bits.join('; '))+'</td><td>'+esc(d.source)+(d.approved&&d.by?' &middot; '+esc(d.by):'')+'</td></tr>';
    });
    box.insertAdjacentHTML('beforeend',h+t+'</table>');
  });
  Array.prototype.forEach.call(document.querySelectorAll('.rec_ck'),function(ck){
    ck.addEventListener('change',function(){
      var d=decFor(ck.getAttribute('data-ser'),ck.getAttribute('data-key'));if(!d) return;
      setApproved(d,ck.checked);render();
    });
  });
  var nrm=decisions.filter(function(d){return d.action==='remove'&&d.approved;}).length;
  $('rec_count').textContent=decisions.length+' recommendation(s); '+nrm+' removal(s) approved';
}
function setApproved(d,on){
  d.approved=!!on;
  if(on){d.by=byName||d.by||'';d.when=new Date().toISOString().slice(0,10);}
  else{d.by='';d.when='';}
}
function renderSample(){
  var pl=planNow(),tb=$('ss_tbody');tb.innerHTML='';$('ss_head').innerHTML='';$('ss_notes').innerHTML='';
  $('ss_cr').textContent=Math.round(100*META.confidence)+'% confidence, '+Math.round(100*META.reliability)+'% reliability (set in the job: confidence, reliability)';
  $('ss_target_show').textContent=targetPct+'%';
  if(!pl||!pl.slices.length) return;
  function f2(v,d){return (v===null||v===undefined)?'':Number(v).toFixed(d===undefined?2:d);}
  function ycell(y,c){return pct(y)+esc(ci(c));}
  var lim=pl.slices.filter(function(r){return r.priority===1;})[0];
  $('ss_head').innerHTML='<div><b>Limiting slice:</b> '+esc(slLabel(lim.slice))+' &mdash; '+(lim.binomial.n===null?'needs more than '+NMAX+' units':(lim.binomial.more===0?'already demonstrates the target':'needs about '+lim.binomial.more+' more passing units'))+' to show a unit yield of at least '+targetPct+'% at '+Math.round(100*META.confidence)+'% confidence (with its '+lim.fails+' observed failing unit(s)).</div><div class="mut">Zero-failure demonstration for '+Math.round(100*META.confidence)+'/'+Math.round(100*META.reliability)+' needs '+pl.zero_fail_n+' units with no failure at all, whatever the data.</div>';
  pl.slices.slice().sort(function(a,b){return a.priority-b.priority;}).forEach(function(r){
    var m=r.margin,mtxt=m.status==='reachable'?('n = '+m.n+(m.n>r.n?' (+'+(m.n-r.n)+')':' (met)')):m.status==='beyond'?('more than '+KTAB_N):m.status==='unreachable'?'not reachable at any n (mean margin '+f2(m.mean)+' vs spread '+f2(m.s)+')':'needs 2+ units';
    var pj=r.projection?('yield '+pct(r.projection.yield.p5)+' / '+pct(r.projection.yield.p50)+' / '+pct(r.projection.yield.p95)+(r.projection.margin?('<br>bound '+f2(r.projection.margin.p5)+' / '+f2(r.projection.margin.p50)+' / '+f2(r.projection.margin.p95)+'; demonstrates in '+(100*r.projection.margin.p_demonstrate).toFixed(0)+'% of resamples'):'')):'';
    var tr=document.createElement('tr');tr.className=r.inconclusive?'inc':'';
    tr.innerHTML='<td class="n">'+r.priority+'</td><td>'+esc(slLabel(r.slice))+'</td><td class="n">'+r.n+(r.n_collected!==r.n?' <span class="mut">(of '+r.n_collected+')</span>':'')+'</td><td class="n">'+r.fails+'</td><td class="n">'+ycell(r.yield,r.ci)+'</td>'
      +'<td class="n">'+(r.zero_fail.applies?(r.zero_fail.more?('+'+r.zero_fail.more):'met'):'<span class="mut">has failures</span>')+'</td>'
      +'<td class="n">'+(r.binomial.n===null?'&gt; '+NMAX:(r.binomial.more?('+'+r.binomial.more+' (n = '+r.binomial.n+')'):'met'))+'</td>'
      +'<td>'+mtxt+'</td><td>'+pj+'</td><td>'+(r.what_if?(pct(r.what_if.yield)+esc(ci(r.what_if.ci))+' <span class="mut">('+r.what_if.units+' units)</span>'):'')+'</td>';
    tb.appendChild(tr);
  });
  var n=[];
  if(pl.slices.some(function(r){return r.inconclusive;})) n.push('Slices shown in grey have fewer than '+META.min_units+' units after removals: their numbers are shown but support no claim.');
  n.push('Assumptions: "with observed failures" assumes every added unit passes; the margin form treats the units\' worst margins as a normal sample (no normality test is made here); projections assume the units measured so far are representative of the units still to come. Removals shrink n, and the n shown is the cleaned n.');
  $('ss_notes').innerHTML=n.map(function(x){return '<div class="mut">'+x+'</div>';}).join('');
}
function renderDrift(){
  var tb=$('dr_tbody');tb.innerHTML='';$('dr_notes').innerHTML='';$('dr_head').innerHTML='';
  var dr=driftNow();
  if(!dr||!dr.slices.length) return;
  function f2(v){return (v===null||v===undefined)?'':Number(v).toFixed(2);}
  function pf(v){return (v===null||v===undefined)?'':(v<0.001?'<0.001':v.toFixed(3));}
  var sm=dr.summary;
  $('dr_head').innerHTML='<div><b>'+sm.flagged+' of '+sm.tested+' slices show a pattern</b> that points at the test rather than the units. '+sm.tests+' tests were run at the '+Math.round(100*dr.alpha)+'% level, so about '+sm.expected_by_chance.toFixed(1)+' flags would appear by chance alone.</div>';
  var VS={trend:'trend over time',station:'failures on one station',date:'failures on one date'};
  dr.slices.forEach(function(r){
    var tr=document.createElement('tr');tr.className=r.inconclusive?'inc':'';
    var trend=r.trend_status==='ok'?('tau '+f2(r.tau)+', p '+pf(r.p)+(r.trend==='worse'?' &mdash; later units are WORSE':(r.trend==='better'?' &mdash; later units are better':'')) ):(r.trend_status==='constant'?'no spread':'<span class="mut">not testable ('+r.dates+' date'+(r.dates===1?'':'s')+')</span>');
    function conc(rows){var fl=rows.filter(function(x){return x.flag;});return fl.length?fl.map(function(x){return esc(x.value)+': '+x.fails+' of '+x.units+' units fail (p '+pf(x.p)+')';}).join('<br>'):(rows.length?'<span class="mut">none</span>':'<span class="mut">n/a</span>');}
    var sig=r.signals.length?r.signals.map(function(k){return VS[k];}).join('; '):'<span class="mut">none</span>';
    tr.innerHTML='<td>'+esc(slLabel(r.slice))+'</td><td class="n">'+r.n+'</td><td class="n">'+r.fails+'</td><td>'+trend+'</td><td>'+conc(r.station_rows)+'</td><td>'+conc(r.date_rows)+'</td><td class="'+(r.signals.length?'dr-flag':'')+'">'+sig+(r.newest_fails&&r.fails?'<br><span class="mut">'+r.newest_fails+' of '+r.fails+' failing units are on the newest date ('+esc(r.date_last)+')</span>':'')+'</td>';
    tb.appendChild(tr);
  });
  var n=['Over ALL units collected in the slice, before any removal. The trend is Kendall\'s tau-b between a unit\'s date and its worst margin (ties allowed; a negative tau means later units sit closer to or past the limit). Station and date concentration ask whether the FAILING units are piled up on one value more than chance allows (hypergeometric). Station and date are the only run attributes the data carries; a condition such as firmware is a slice dimension instead.',
    'A flag is a pointer, not proof: the p-values are not corrected for the number of slices and tests, and a flag says "look at the test conditions (re-run) before removing units". Nothing here changes a recommendation or a decision.'];
  if(dr.slices.some(function(r){return r.inconclusive;})) n.unshift('Slices shown in grey have fewer than '+META.min_units+' units: their numbers are shown but they are never flagged.');
  $('dr_notes').innerHTML=n.map(function(x){return '<div class="mut">'+x+'</div>';}).join('');
}
function renderSug(){
  var tb=$('sg_tbody');tb.innerHTML='';$('sg_notes').innerHTML='';$('sg_head').innerHTML='';$('sg_err').textContent='';
  $('sg_guard').value=sgIn.g;$('sg_guard').placeholder=String(META.suggest_guard);
  $('sg_step').value=sgIn.s;$('sg_step').placeholder=META.suggest_step?String(META.suggest_step):'none';
  var sg;
  try{sg=suggestNow();}catch(e){$('sg_err').textContent=String(e.message||e);return;}
  if(!sg||!sg.slices.length) return;
  function f3(v){return (v===null||v===undefined)?'':String(Number(Number(v).toPrecision(6)));}
  function sgn(v){return v===null?'':((v>=0?'+':'')+f3(v));}
  function yl(k,n,lw){return k+' / '+n+' (lower bound '+pct(lw)+')';}
  function specTxt(r,tight){
    var o=[];
    if(r.has_hi) o.push(r.spec_hi!==null?('upper '+f3(tight?r.spec_tight_hi:r.spec_final_hi)):('upper: shift '+sgn(tight?r.shift_tight:r.shift_hi)));
    if(r.has_lo) o.push(r.spec_lo!==null?('lower '+f3(tight?r.spec_tight_lo:r.spec_final_lo)):('lower: shift '+sgn(tight?r.shift_tight:r.shift_lo)));
    return o.join('; ');
  }
  var TP=Math.round(100*sg.target_yield*1000)/1000;
  if(sg.overall){var b=sg.slices.filter(function(r){return r.key===sg.overall.key;})[0];
    $('sg_head').innerHTML='<div><b>One spec for every conclusive slice:</b> move the limits outward by '+sgn(sg.overall.shift)+' (negative = they could be tighter); the slice that binds it is '+esc(slLabel(b.slice))+'.</div>';}
  sg.slices.forEach(function(r){
    var tr=document.createElement('tr');tr.className=r.inconclusive?'inc':'';
    var cells;
    if(r.status==='ok') cells='<td class="n">'+r.k_required+' of '+r.n+'</td><td class="n">'+yl(r.k_now,r.n,r.lower_now)+'</td><td>'+esc(specTxt(r,true))+'<br><span class="mut">shift '+sgn(r.shift_tight)+'</span></td><td><b>'+esc(specTxt(r,false))+'</b><br><span class="mut">shift '+sgn(r.shift_final)+(r.shift_hi!==null&&r.shift_lo!==null&&r.shift_hi!==r.shift_lo?' (hi '+sgn(r.shift_hi)+', lo '+sgn(r.shift_lo)+')':'')+'</span></td><td class="n">'+yl(r.k_final,r.n,r.lower_final)+'</td>';
    else if(r.status==='needs_units') cells='<td colspan="5">no spec can demonstrate '+TP+'% with '+r.n+' units at '+Math.round(100*sg.confidence)+'% confidence (needs at least '+r.zero_fail_n+' units): more units, not a different spec.</td>';
    else cells='<td colspan="5">no scored units</td>';
    tr.innerHTML='<td>'+esc(slLabel(r.slice))+'</td><td class="n">'+r.n+'</td>'+cells;
    tb.appendChild(tr);
  });
  var n=['The suggestion is the smallest outward move of the spec (the limit moves with it, on this scenario\'s uncertainty basis) under which enough of THESE units pass for the lower bound on the unit yield to reach '+TP+'% at '+Math.round(100*sg.confidence)+'% confidence. It describes this sample: a different population needs it re-derived. Rounding is always outward, so it can only keep or raise the yield. Where a slice has one spec value the absolute number is given, otherwise only the shift.'];
  if(sg.slices.some(function(r){return r.inconclusive;})) n.unshift('Slices shown in grey have fewer than '+META.min_units+' units after removals: their numbers are shown but support no claim and are left out of the one-spec line.');
  $('sg_notes').innerHTML=n.map(function(x){return '<div class="mut">'+x+'</div>';}).join('');
}
function renderNorm(){
  var nm=normNow(),tb=$('nm_tbody');tb.innerHTML='';$('nm_notes').innerHTML='';
  if(!nm) return;
  function g(v){return (v===null||v===undefined||!isFinite(v))?'':Number(v).toPrecision(4);}
  var VT={no_evidence_against:'no evidence against',not_normal:'NOT normal',zero_spread:'no spread',too_few:'needs 3+ units'};
  nm.rows.forEach(function(r){
    var k=r.kept,a=r.all,tr=document.createElement('tr');tr.className=k.n<META.min_units?'inc':'';
    tr.innerHTML='<td>'+esc(slLabel(r.slice))+'</td><td class="n">'+k.n+'</td><td class="n">'+g(k.W)+'</td><td class="n">'+g(k.p)+'</td><td class="n">'+g(k.skew)+'</td><td class="n">'+g(k.kurt)+'</td><td class="nm-'+k.verdict+'">'+VT[k.verdict]+'</td><td class="n">'+a.n+'</td><td class="n">'+g(a.p)+'</td><td class="nm-'+a.verdict+'">'+VT[a.verdict]+'</td><td>'+(r.flips?'<b>yes</b>':'no')+'</td><td>'+esc(r.note)+'</td><td>'+qqSvg(r.qq)+'</td>';
    tb.appendChild(tr);
  });
  var n=['Shapiro-Wilk on each unit\'s worst margin, for the units that stay (kept) and for every collected unit (all), at the '+nm.alpha+' level. With fewer than '+NORM.lowN+' units the test sees only gross departures, so "no evidence against" is NOT evidence of normality. "flips" = removing units changed the verdict. Q-Q plot: kept units, the line passes through the quartiles. Describes only: it changes no verdict, decision or Cpk.'];
  $('nm_notes').innerHTML=n.map(function(x){return '<div class="mut">'+x+'</div>';}).join('');
}
function renderCap(){
  var cp0=capNow(),tb=$('cap_tbody');tb.innerHTML='';$('cap_notes').innerHTML='';
  $('cap_cr').textContent=Math.round(100*META.confidence)+'% confidence (set in the job: confidence)';
  $('cap_target').value=capIn.t;$('cap_target').placeholder=String(META.cpk_target);
  if(!cp0||!cp0.slices.length) return;
  function f2(v,d){return (v===null||v===undefined)?'':Number(v).toFixed(d===undefined?2:d);}
  function cv(v){return v===null||v===undefined?'':(v===Infinity?'&gt; 100':(v===-Infinity?'&lt; -100':f2(v,2)));}
  var VT={capable:'capable (demonstrated)',not_demonstrated:'not demonstrated',below:'below target',nodata:'needs 2+ units',zero_spread:'no spread (Cpk undefined)'};
  cp0.slices.forEach(function(r){
    var tr=document.createElement('tr');tr.className=r.inconclusive?'inc':'';
    tr.innerHTML='<td>'+esc(slLabel(r.slice))+'</td><td class="n">'+r.n+(r.n_collected!==r.n?' <span class="mut">(of '+r.n_collected+')</span>':'')+'</td><td class="n">'+f2(r.mean)+'</td><td class="n">'+f2(r.s)+'</td><td class="n">'+cv(r.cpk)+'</td><td class="n">'+(r.lo===null?'':cv(r.lo)+' &ndash; '+cv(r.hi))+'</td><td class="cap-'+r.verdict+'">'+VT[r.verdict]+'</td>';
    tb.appendChild(tr);
  });
  var n=["Cpk here = mean worst margin / (3 x its standard deviation), over the cleaned units: each unit contributes the margin of its worst scored point to the nearest limit, so a one-sided spec is handled without a special case. Cp is not given (a margin carries no spec width). It is the capability of the unit's worst point, so it is lower than a Cpk over all points pooled.",
    'The interval is a seeded bootstrap over units; it is a little narrow at small n. Capable means the LOWER end is at or above the target. Cpk assumes roughly normal margins; the Normality section below tests that.'];
  if(cp0.slices.some(function(r){return r.inconclusive;})) n.unshift('Slices shown in grey have fewer than '+META.min_units+' units after removals: their numbers are shown but support no claim.');
  $('cap_notes').innerHTML=n.map(function(x){return '<div class="mut">'+x+'</div>';}).join('');
}
function renderSanity(){
  var sn=sanityNow();
  ['san_conc','san_dist','san_flips','san_multi'].forEach(function(id){$(id).innerHTML='';});
  $('san_target').value=targetPct;
  if(!sn) return;
  var c=sn.concentration,h='';
  if(!c.removed) h='<div class="mut">No removals are approved, so there is nothing to check.</div>';
  else{
    c.flags.forEach(function(r){h+='<div class="note san-flag">Removals are concentrated on <b>'+esc(r.attr)+' = '+esc(r.value===''?'(none)':r.value)+'</b>: '+r.removed+' of the '+c.removed+' removed unit-slices ('+(100*r.share_removed).toFixed(0)+'%) against '+(100*r.share_all).toFixed(0)+'% of all unit-slices (chance of this by random removal: p = '+r.p.toExponential(2)+'). That points at the test, station or day, not at the units.</div>';});
    if(!c.flags.length) h+='<div class="mut">No station, date or slice value holds a share of the removals that random removal would not explain (p &gt; '+SAN.alpha+', or fewer than '+SAN.minRemoved+' removed).</div>';
    var t='<table><tr><th>attribute</th><th>value</th><th class="n">removed</th><th class="n">all unit-slices</th><th class="n">share of removed</th><th class="n">share of all</th><th class="n">p</th></tr>';
    c.rows.filter(function(r){return r.removed>0;}).forEach(function(r){t+='<tr class="'+(r.flag?'flag':'')+'"><td>'+esc(r.attr)+'</td><td>'+esc(r.value===''?'(none)':r.value)+'</td><td class="n">'+r.removed+'</td><td class="n">'+r.all+'</td><td class="n">'+(100*r.share_removed).toFixed(0)+'%</td><td class="n">'+(100*r.share_all).toFixed(0)+'%</td><td class="n">'+r.p.toExponential(2)+'</td></tr>';});
    h+=t+'</table>';
  }
  $('san_conc').innerHTML=h;
  var d=sn.distribution,sl=selKey?lastEval.slices.filter(function(s){return s.key===selKey;})[0]:null;
  $('san_dist_scope').textContent=sl?('Showing slice '+slLabel(sl.slice)+' only (clicked in the yield table)'):'Showing every slice';
  $('san_dist_all').style.display=sl?'':'none';
  if(!d) $('san_dist').innerHTML='<div class="mut">No scored units.</div>';
  else{
    var W=600,H=150,L=40,B=22,nb=d.kept.length,bw=(W-L-8)/nb,mx=Math.max(1,Math.max.apply(null,d.kept.concat(d.removed)));
    var lo=d.edges[0],hi=d.edges[nb],svg='<svg viewBox="0 0 '+W+' '+(H+B)+'" width="'+W+'" height="'+(H+B)+'" role="img" aria-label="Worst margin of kept and removed units">';
    for(var i=0;i<nb;i++){
      var hk=(H-8)*d.kept[i]/mx,hr=(H-8)*d.removed[i]/mx;
      svg+='<rect class="bar_kept" data-n="'+d.kept[i]+'" x="'+(L+i*bw+1)+'" y="'+(H-hk)+'" width="'+(bw-2)+'" height="'+hk+'" fill="var(--ok)" opacity=".55"><title>kept: '+d.kept[i]+'</title></rect>';
      svg+='<rect class="bar_removed" data-n="'+d.removed[i]+'" x="'+(L+i*bw+bw*0.25)+'" y="'+(H-hr)+'" width="'+(bw*0.5)+'" height="'+hr+'" fill="var(--bad)" opacity=".75"><title>removed: '+d.removed[i]+'</title></rect>';
    }
    if(lo<=0&&hi>=0){var zx=L+(W-L-8)*(0-lo)/(hi-lo);svg+='<line x1="'+zx+'" x2="'+zx+'" y1="0" y2="'+H+'" stroke="currentColor" stroke-dasharray="4 3"/><text x="'+(zx+3)+'" y="10" font-size="11" fill="currentColor">limit</text>';}
    svg+='<line x1="'+L+'" x2="'+(W-8)+'" y1="'+H+'" y2="'+H+'" stroke="currentColor"/><text x="'+L+'" y="'+(H+15)+'" font-size="11" fill="currentColor">'+lo.toFixed(2)+'</text><text x="'+(W-8)+'" y="'+(H+15)+'" font-size="11" text-anchor="end" fill="currentColor">'+hi.toFixed(2)+'</text><text x="'+((L+W)/2)+'" y="'+(H+15)+'" font-size="11" text-anchor="middle" fill="currentColor">worst margin to the limit (below 0 = fails)</text></svg>';
    function row(n,s){return '<tr><td>'+n+'</td><td class="n">'+s.n+'</td><td class="n">'+(s.mean===null?'':s.mean.toFixed(3))+'</td><td class="n">'+(s.median===null?'':s.median.toFixed(3))+'</td><td class="n">'+(s.min===null?'':s.min.toFixed(3))+'</td><td class="n">'+(s.max===null?'':s.max.toFixed(3))+'</td></tr>';}
    $('san_dist').innerHTML=svg+'<div class="mut"><span class="up">&#9632;</span> kept &nbsp; <span class="down">&#9632;</span> removed</div><table style="width:auto"><tr><th></th><th class="n">unit-slices</th><th class="n">mean</th><th class="n">median</th><th class="n">min</th><th class="n">max</th></tr>'+row('kept',d.stats.kept)+row('removed',d.stats.removed)+'</table>';
  }
  var f=sn.flips,fh='';
  if(!f.length) fh='<div class="mut">No slice changes verdict (meets / below the '+targetPct+'% target / inconclusive) when the removals are applied.</div>';
  else{fh='<table><tr><th>slice</th><th>as collected</th><th>cleaned</th></tr>';f.forEach(function(r){fh+='<tr><td>'+esc(slLabel(r.slice))+'</td><td>'+r.before+' ('+pct(r.yield_before)+')</td><td><b>'+r.after+'</b> ('+pct(r.yield_after)+')</td></tr>';});fh+='</table>';}
  $('san_flips').innerHTML=fh;
  var m=sn.multi,mh='';
  if(!m.length) mh='<div class="mut">No unit is removed from more than one slice.</div>';
  else{mh='<table><tr><th>unit</th><th class="n">removed from</th><th class="n">measured in</th><th>note</th></tr>';m.forEach(function(r){mh+='<tr><td>'+esc(r.serial)+'</td><td class="n">'+r.removed_slices+'</td><td class="n">'+r.slices+'</td><td>'+(r.all?'removed from EVERY slice it was measured in: a unit-level problem (consider a whole-unit decision)':'removed from some slices only')+'</td></tr>';});mh+='</table>';}
  $('san_multi').innerHTML=mh;
}
function renderNotes(){
  var n=[];
  if(recsFor!==null&&recsFor!==curName) n.push('The recommendations below were computed for scenario "'+recsFor+'"; the scenario now selected is "'+curName+'". Yield is recomputed live; recommendations are not (re-run <code>py padb_assess.py</code> to recompute for a different spec).');
  else if(edited[curName]) n.push('This scenario has been edited in the page. Yield is live; the recommendations were computed for the scenario as saved in the file.');
  if(lastEval&&lastEval.unknown_removals.length) n.push(lastEval.unknown_removals.length+' approved removal(s) match no scored unit in this scenario ('+esc(lastEval.unknown_removals.slice(0,3).map(function(r){return r.serial+' '+slLabel(r.slice);}).join('; '))+'): they will refuse the cleaned-data write.');
  if(lastEval){var big=lastEval.slices.filter(function(s){return s.n_removed&&s.collected.units&&s.n_removed/s.collected.units>META.removal_warn;});
    if(big.length) n.push('Sanity: more than '+Math.round(100*META.removal_warn)+'% of the units would be removed from '+big.map(function(s){return slLabel(s.slice);}).join('; ')+'. A removal that large usually points at the test or the spec, not the units.');}
  var inc=lastEval?lastEval.slices.filter(function(s){return s.inconclusive;}).length:0;
  if(inc) n.push(inc+' slice(s) have fewer than '+META.min_units+' scored units after removals and are inconclusive (greyed): no claim is made for them.');
  $('notes').innerHTML=n.map(function(t){return '<div class="note">'+t+'</div>';}).join('');
  var ap=decisions.some(function(d){return d.approved;});
  $('btn_dec').disabled=ap&&!byName;
  $('btn_dec').title=(ap&&!byName)?'Enter who approved these decisions first':'Download decisions.json';
  var cmd='py padb_assess_apply.py '+META.job_name;
  $('apply_cmd').textContent=cmd+'   # writes the cleaned parquet from the approved removals in decisions.json';
}

/* ---- export ---- */
function download(name,text,type){
  var a=document.createElement('a');a.href=URL.createObjectURL(new Blob([text],{type:type||'application/json'}));a.download=name;document.body.appendChild(a);a.click();
  setTimeout(function(){URL.revokeObjectURL(a.href);a.remove();},500);
}
function decisionsDoc(){return {decisions:decisions.map(function(d){return JSON.parse(JSON.stringify(d));})};}
function scenariosDoc(){return {scenarios:JSON.parse(JSON.stringify(scen))};}
function yieldCsv(){
  var rows=[['slice','units_collected','units_cleaned','unit_yield_collected','ci_lo','ci_hi','unit_yield_cleaned','point_yield_collected','removed','inconclusive']];
  if(lastEval) lastEval.slices.forEach(function(s){var c=s.collected,k=s.cleaned;
    rows.push([slLabel(s.slice),c.units,k.units,c.unit_yield,c.ci[0],c.ci[1],k.unit_yield,c.point_yield,s.n_removed,s.inconclusive?'yes':'']);});
  return rows.map(function(r){return r.map(function(v){v=(v===null||v===undefined)?'':String(v);return /[",\n]/.test(v)?'"'+v.replace(/"/g,'""')+'"':v;}).join(',');}).join('\n')+'\n';
}

/* ---- wiring ---- */
function selectScenario(name){
  curName=name;
  var m=mergeDecisions(decisions,recsBy[name]||[]);
  if(recsBy[name]){decisions=m.decisions;recsFor=name;}
  fillScenarioSelect();writeScenarioFields();render();
}
function wire(){
  $('sc_sel').addEventListener('change',function(){selectScenario($('sc_sel').value);});
  ['sc_hi','sc_lo','sc_total','sc_mu','sc_denv','sc_gb'].forEach(function(id){$(id).addEventListener('input',function(){readScenarioFields();fillScenarioSelect();render();});});
  $('sc_mode').addEventListener('change',function(){syncModeVisibility();readScenarioFields();fillScenarioSelect();render();});
  $('sc_ranges').addEventListener('input',function(){readScenarioFields();fillScenarioSelect();render();});
  $('sc_ranges').addEventListener('click',function(ev){if(ev.target.classList.contains('rg_del')){ev.target.closest('tr').remove();readScenarioFields();fillScenarioSelect();render();}});
  $('sc_add_range').addEventListener('click',function(){addRangeRow();});
  $('sc_clone').addEventListener('click',function(){
    var n=prompt('Name for the new scenario (a copy of "'+curName+'")','');if(!n||!n.trim()||scen[n.trim()]) return;
    n=n.trim();scen[n]=JSON.parse(JSON.stringify(scen[curName]));edited[n]=true;curName=n;fillScenarioSelect();writeScenarioFields();render();});
  $('sc_del').addEventListener('click',function(){
    if(Object.keys(scen).length<2||!confirm('Delete scenario "'+curName+'" from this page?')) return;
    delete scen[curName];delete edited[curName];curName=Object.keys(scen)[0];fillScenarioSelect();writeScenarioFields();render();});
  [['ss_ntarget','nt'],['ss_add_pass','ap'],['ss_add_fail','af'],['ss_like_ser','ls'],['ss_like_k','lk']].forEach(function(p){$(p[0]).addEventListener('input',function(){ssIn[p[1]]=$(p[0]).value;renderSample();save();});});
  $('cap_target').addEventListener('input',function(){capIn.t=$('cap_target').value;renderCap();save();});
  [['sg_guard','g'],['sg_step','s']].forEach(function(p){$(p[0]).addEventListener('input',function(){sgIn[p[1]]=$(p[0]).value;renderSug();save();});});
  $('san_target').addEventListener('input',function(){var v=Number($('san_target').value);if(isFinite(v)&&v>0&&v<=100){targetPct=v;renderSanity();renderSug();save();}});
  $('san_dist_all').addEventListener('click',function(){selKey=null;renderYield();renderUnits();renderSanity();});
  $('by_name').addEventListener('input',function(){byName=$('by_name').value.trim();renderNotes();save();});
  $('btn_approve_remove').addEventListener('click',function(){decisions.forEach(function(d){if(d.action==='remove') setApproved(d,true);});render();});
  $('btn_approve_all').addEventListener('click',function(){decisions.forEach(function(d){setApproved(d,true);});render();});
  $('btn_approve_none').addEventListener('click',function(){decisions.forEach(function(d){setApproved(d,false);});render();});
  $('man_add').addEventListener('click',function(){
    var ser=$('man_ser').value.trim(),sl={};
    META.slice_dims.forEach(function(dm,i){var v=$('man_dim_'+i).value;if(v!=='') sl[dm]=v;});
    if(!ser||SERIAL_IX[ser]===undefined){$('man_msg').textContent='Unknown serial number.';return;}
    var act=$('man_act').value,d={serial:ser,slice:sl,action:act,reason:$('man_reason').value||'manual',evidence:{},source:'manual',approved:false,by:'',when:''};
    if(decFor(ser,slKey(sl))){$('man_msg').textContent='That unit and slice already has a decision: untick or change it in the list.';return;}
    $('man_msg').textContent='';decisions.push(d);render();});
  $('btn_dec').addEventListener('click',function(){download('decisions.json',JSON.stringify(decisionsDoc(),null,2)+'\n');});
  $('btn_scn').addEventListener('click',function(){download('scenarios.json',JSON.stringify(scenariosDoc(),null,2)+'\n');});
  $('btn_csv').addEventListener('click',function(){download('yield_table.csv',yieldCsv(),'text/csv');});
  $('btn_reset').addEventListener('click',function(){
    if(!confirm('Reset this page to the files it was built from? Scenario edits and approvals made here are discarded.')) return;
    try{localStorage.removeItem(STATE_KEY);}catch(e){}
    initFresh();selKey=null;$('by_name').value='';$('ss_ntarget').value='';$('ss_add_pass').value='';$('ss_add_fail').value='';$('ss_like_ser').value='';$('ss_like_k').value='';$('cap_target').value='';$('sg_guard').value='';$('sg_step').value='';fillScenarioSelect();writeScenarioFields();render();});
  $('btn_help').addEventListener('click',function(){var h=$('help');h.style.display=(h.style.display==='block')?'none':'block';});
}
function init(){
  if(!load()) initFresh();
  $('ss_ntarget').value=ssIn.nt;$('ss_add_pass').value=ssIn.ap;$('ss_add_fail').value=ssIn.af;$('ss_like_ser').value=ssIn.ls;$('ss_like_k').value=ssIn.lk;
  $('by_name').value=byName;
  fillScenarioSelect();writeScenarioFields();wire();render();
}
window.PADB_ASSESS={evaluate:function(sc,rm){return evaluate(sc,rm||[]);},effLimits:effLimits,cp:cp,mergeDecisions:mergeDecisions,
  state:function(){return {scen:scen,cur:curName,decisions:decisions,by:byName,lastErr:lastErr};},decisionsDoc:decisionsDoc,scenariosDoc:scenariosDoc,yieldCsv:yieldCsv,
  last:function(){return lastEval;},sanity:function(){return sanityNow();},samplesize:function(){return planNow();},capability:function(){return capNow();},normality:function(){return normNow();},qqsvg:function(p){return qqSvg(p);},swilk:function(v){return normDescribe(v);},ppf:function(p){return ppfStd(p);},suggest:function(){return suggestNow();},drift:function(){return driftNow();},evidence:function(){return evidenceNow();},evCore:function(s,e,m){return evalCore(s,e,m);},driftCore:function(s,mu,al){return driftCore(s,mu,al);},erfc:function(x){return erfc(x);},kendall:function(a,b){return kendallTau(a,b);},kRequired:function(n,C,t){return kRequired(n,C,t);},refresh:function(){render();},setTarget:function(v){targetPct=v;renderSanity();save();},setByName:function(n){$('by_name').value=n;byName=n;renderNotes();save();}};
document.addEventListener('DOMContentLoaded',init);
})();
"""
