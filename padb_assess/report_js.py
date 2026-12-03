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
td.n,th.n{text-align:right;font-variant-numeric:tabular-nums}tr.inc td{color:var(--inc);background:var(--hd)}tr.sel td{outline:2px solid var(--acc);outline-offset:-2px}
tr.clk{cursor:pointer}.note{background:var(--warn);border:1px solid var(--warnb);border-radius:4px;padding:6px 9px;margin:8px 0}.err{color:var(--bad);font-weight:600}
.mut{color:var(--mut)}.badge{display:inline-block;border-radius:10px;padding:0 8px;font-size:12px;border:1px solid var(--line)}
.b-remove{border-color:var(--bad);color:var(--bad)}.b-rerun{border-color:var(--warnb)}.b-keep{border-color:var(--ok);color:var(--ok)}
.up{color:var(--ok)}.down{color:var(--bad)}.row{display:flex;flex-wrap:wrap;gap:6px 12px;align-items:center;margin:4px 0}
#help{display:none}code,pre{font:12px ui-monospace,Consolas,monospace}pre{background:var(--hd);padding:6px;border-radius:4px;overflow:auto}
.chip{background:var(--warn);border:1px solid var(--warnb);border-radius:12px;padding:2px 10px}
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
var selKey=null, byName='', edited={}, lastEval=null, lastErr='';

function isNum(v){return typeof v==='number'&&isFinite(v);}
function fin(a,i){var v=a[i];return (v===null||v===undefined)?NaN:v;}
function cols(){
  if(cols.c) return cols.c;
  function f(a){var o=new Float64Array(N);for(var i=0;i<N;i++){var v=a[i];o[i]=(v===null||v===undefined)?NaN:v;}return o;}
  cols.c={x:f(ROWS.x),v:f(ROWS.v),lh:f(ROWS.lh),ll:f(ROWS.ll),sh:f(ROWS.sh),sl:f(ROWS.sl),uh:f(ROWS.uh),ul:f(ROWS.ul),u:Int32Array.from(ROWS.u),s:Int32Array.from(ROWS.s)};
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
  var c=cols(),e=effLimits(sc),pts=new Int32Array(S*U),fl=new Int32Array(S*U);
  for(var i=0;i<N;i++){
    var h=e.hi[i],l=e.lo[i];
    if(isNaN(h)&&isNaN(l)) continue;
    var k=c.s[i]*U+c.u[i];pts[k]++;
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
    for(var u=0;u<U;u++){var k2=s*U+u;if(!pts[k2]) continue;var x={u:u,pts:pts[k2],fails:fl[k2],rm:rm[k2]};us.push(x);if(!x.rm) cl.push(x);else removedTotal++;}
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

/* ---- helpers for the page ---- */
function esc(s){return String(s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');}
function pct(v){return v===null||v===undefined?'n/a':(100*v).toFixed(1)+'%';}
function ci(c){return (c&&c[0]!==null)?' ['+(100*c[0]).toFixed(0)+'-'+(100*c[1]).toFixed(0)+']':'';}
function slLabel(sl){var o=[];META.slice_dims.forEach(function(d){if(sl[d]!==undefined) o.push(d+'='+sl[d]);});return o.join(', ')||'(all)';}
function $(id){return document.getElementById(id);}

/* ---- state persistence (cleared by Reset) ---- */
function save(){
  try{localStorage.setItem(STATE_KEY,JSON.stringify({scen:scen,cur:curName,decisions:decisions,by:byName,edited:edited,recsFor:recsFor}));}catch(e){}
}
function load(){
  try{var o=JSON.parse(localStorage.getItem(STATE_KEY)||'null');if(o&&o.scen&&o.cur&&o.scen[o.cur]){scen=o.scen;curName=o.cur;decisions=o.decisions||[];byName=o.by||'';edited=o.edited||{};recsFor=o.recsFor||null;return true;}}catch(e){}
  return false;
}
function initFresh(){
  scen=JSON.parse(JSON.stringify(ASSESS_SCENARIOS));curName=ASSESS_DEFAULT;edited={};byName='';
  decisions=JSON.parse(JSON.stringify(ASSESS_DECISIONS));recsFor=ASSESS_DEFAULT;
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
  renderYield();renderUnits();renderRecs();renderNotes();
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
    tr.addEventListener('click',function(){selKey=(selKey===s.key)?null:s.key;renderYield();renderUnits();});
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
    initFresh();selKey=null;$('by_name').value='';fillScenarioSelect();writeScenarioFields();render();});
  $('btn_help').addEventListener('click',function(){var h=$('help');h.style.display=(h.style.display==='block')?'none':'block';});
}
function init(){
  if(!load()) initFresh();
  $('by_name').value=byName;
  fillScenarioSelect();writeScenarioFields();wire();render();
}
window.PADB_ASSESS={evaluate:function(sc,rm){return evaluate(sc,rm||[]);},effLimits:effLimits,cp:cp,mergeDecisions:mergeDecisions,
  state:function(){return {scen:scen,cur:curName,decisions:decisions,by:byName,lastErr:lastErr};},decisionsDoc:decisionsDoc,scenariosDoc:scenariosDoc,yieldCsv:yieldCsv,
  last:function(){return lastEval;},setByName:function(n){$('by_name').value=n;byName=n;renderNotes();save();}};
document.addEventListener('DOMContentLoaded',init);
})();
"""
