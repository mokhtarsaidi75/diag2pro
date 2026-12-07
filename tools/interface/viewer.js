/* ---------- visionneuse hexadécimale : fichier complet, défilement virtuel ---------- */
const ORI_C=i=>341.5+LAY.dx/4+1.2+(i-7.5)*25.63*Math.min(1.25,(441+LAY.dx/2)/441)+ORI_DX;
const MOD_C=i=>789+3*LAY.dx/4+4+(i-7.5)*26.4*Math.min(1.25,(452+LAY.dx/2)/452)+MOD_DX;
const RH=32.8; let VIS=8, NV=10;
const HX=Array.from({length:256},(_,i)=>i.toString(16).toUpperCase().padStart(2,'0'));
const V={ori:null,mod:null,mask:null,base:0,n:0,len:0,pos:0,sel:-1,reveal:Infinity,dim:true,zones:[],zi:-1,scan:false,head:false,nchg:0};
let pool=[], avail=null, curMatch=null;
const sleep=ms=>new Promise(r=>setTimeout(r,ms));
function buildPool(){
  const box=$('rows'); box.querySelectorAll('.row,.selbox').forEach(e=>e.remove()); pool=[];
  const sb=document.createElement('div'); sb.className='selbox'; sb.id='selbox'; sb.style.display='none'; sb.style.width=(1013+LAY.dx)+'px'; box.appendChild(sb);
  for(let k=0;k<NV;k++){
    const r=document.createElement('div'); r.className='row'; r.style.display='none'; r.style.width=(1015+LAY.dx)+'px';
    let h='<div class="ad"></div>';
    for(let j=0;j<16;j++) h+='<div class="b" style="left:'+(ORI_C(j)-13).toFixed(2)+'px"></div>';
    for(let j=0;j<16;j++) h+='<div class="bx" style="left:'+(MOD_C(j)-12.25).toFixed(2)+'px;top:'+(3.5-ROW_DY)+'px;display:none"></div>';
    for(let j=0;j<16;j++) h+='<div class="b m" style="left:'+(MOD_C(j)-13).toFixed(2)+'px"></div>';
    r.innerHTML=h; box.appendChild(r);
    const c=[...r.children];
    pool.push({el:r,ad:c[0],o:c.slice(1,17),bx:c.slice(17,33),m:c.slice(33,49)});
  }
}
function maxPos(){return Math.max(0,V.n-VIS);}
function draw(){
  $('hint').style.display=V.n?'none':'block';
  if(V.pos>maxPos())V.pos=maxPos(); if(V.pos<0)V.pos=0;
  const p0=Math.floor(V.pos), fr=V.pos-p0;
  for(let k=0;k<NV;k++){
    const P=pool[k], idx=p0+k;
    if(idx>=V.n){P.el.style.display='none';continue;}
    P.el.style.display=''; P.el.style.top=((k-fr)*RH+1.5+ROW_DY)+'px';
    P.el.classList.toggle('sel',!V.head&&idx===V.sel);
    P.ad.textContent='0x'+(V.base+idx*16).toString(16).toUpperCase().padStart(6,'0');
    const off=idx*16, rev=idx<=V.reveal;
    for(let j=0;j<16;j++){
      const o=off+j;
      if(o>=V.len){P.o[j].textContent='';P.m[j].textContent='';P.bx[j].style.display='none';continue;}
      P.o[j].textContent=HX[V.ori[o]];
      const ch=!!(V.mask&&V.mask[o]&&rev);
      P.m[j].textContent=HX[(ch&&V.mod)?V.mod[o]:V.ori[o]];
      P.bx[j].style.display=ch?'':'none';
      P.m[j].className=ch?'b m c':(V.dim?'b m dim':'b m');
    }
  }
  const sb=$('selbox');
  if(V.head){sb.style.display='';sb.style.top=(3*RH+1.5+0.9)+'px';}
  else if(V.sel>=0&&V.sel>=p0-1&&V.sel<=p0+NV){sb.style.display='';sb.style.top=((V.sel-V.pos)*RH+1.5+0.9)+'px';}
  else sb.style.display='none';
  drawThumb();
}
function MMH(){return 263+LAY.dy;}
function drawMM(){
  const c=$('mm'),t=$('mmT'),show=V.n>VIS;
  c.style.display=t.style.display=show?'':'none'; if(!show) return;
  const g=c.getContext('2d'),H=c.height,W=c.width; g.clearRect(0,0,W,H);
  g.fillStyle='#1b2325'; g.fillRect(0,0,W,H);
  g.fillStyle='#35e6a0';
  V.zones.forEach(z=>{const y=z.s/V.n*H,h=Math.max(3,(z.e-z.s+1)/V.n*H); g.fillRect(0,y,W,h);});
}
function drawThumb(){
  if(V.n<=VIS) return;
  const h=Math.max(12,VIS/V.n*MMH()), y=(V.pos/Math.max(1,maxPos()))*(MMH()-h);
  const t=$('mmT'); t.style.height=h+'px'; t.style.top=(52+y)+'px';
}
function gotoPos(p,anim){
  stopScan();
  p=Math.max(0,Math.min(maxPos(),p));
  if(!anim){V.pos=p;draw();return;}
  const s=V.pos,t0=performance.now(),T=420;
  const f=t=>{const u=Math.min(1,(t-t0)/T),e=1-Math.pow(1-u,3); V.pos=s+(p-s)*e; draw(); if(u<1) requestAnimationFrame(f);};
  requestAnimationFrame(f);
}
$('tbl').addEventListener('wheel',e=>{ if(!V.n) return; e.preventDefault();
  const d=e.deltaMode===1?e.deltaY:e.deltaY/RH; gotoPos(V.pos+d,false); },{passive:false});
(function(){
  const c=$('mm'); let drag=false;
  const at=e=>{const r=c.getBoundingClientRect(); const y=(e.clientY-r.top)/r.height; gotoPos(y*V.n-VIS/2,false);};
  c.addEventListener('mousedown',e=>{drag=true;at(e);e.preventDefault();});
  $('mmT').addEventListener('mousedown',e=>{drag=true;e.preventDefault();});
  addEventListener('mousemove',e=>{if(drag)at(e);}); addEventListener('mouseup',()=>drag=false);
})();
addEventListener('keydown',e=>{
  if(e.key==='F11'){e.preventDefault(); const a=A(); if(a) try{a.win_full();}catch(err){} return;}
  if(!V.n||document.activeElement&&document.activeElement.tagName==='SELECT') return;
  const k=e.key, m={ArrowDown:1,ArrowUp:-1,PageDown:VIS,PageUp:-VIS};
  if(k in m){gotoPos(V.pos+m[k],false);e.preventDefault();}
  else if(k==='Home'){gotoPos(0,true);e.preventDefault();}
  else if(k==='End'){gotoPos(maxPos(),true);e.preventDefault();}
  else if(k==='ArrowRight'&&V.zones.length){goZone((V.zi+1)%V.zones.length);e.preventDefault();}
  else if(k==='ArrowLeft'&&V.zones.length){goZone((V.zi-1+V.zones.length)%V.zones.length);e.preventDefault();}
});
function computeMask(){
  const m=new Uint8Array(V.len); let c=0;
  for(let i=0;i<V.len;i++) if(V.ori[i]!==V.mod[i]){m[i]=1;c++;}
  V.mask=m; V.nchg=c; computeZones();
}
function computeZones(){
  const z=[]; let cur=null;
  for(let r=0;r<V.n;r++){
    const o=r*16; let any=false;
    for(let j=0;j<16&&o+j<V.len;j++) if(V.mask[o+j]){any=true;break;}
    if(any){ if(cur&&r-cur.e<=3) cur.e=r; else {cur={s:r,e:r}; z.push(cur);} }
  }
  V.zones=z; V.zi=-1;
}
function goZone(k){
  if(!V.zones.length) return;
  V.zi=k; const z=V.zones[k]; V.sel=z.s; gotoPos(z.s-3,true);
  $('t_pill').textContent='Zone '+(k+1)+' / '+V.zones.length+'  ›';
}
function stopScan(){ if(V.scan){V.scan=false;V.head=false;V.reveal=Infinity;} }
function runScan(){
  return new Promise(res=>{
    const mp=maxPos(), T=Math.min(9000,Math.max(3500,V.n*0.05));
    V.scan=true; V.head=true; V.sel=-1; V.pos=0; V.reveal=2; const t0=performance.now();
    const step=t=>{
      if(!V.scan){draw();res();return;}
      const u=Math.min(1,(t-t0)/T), e=u<.5?2*u*u:1-Math.pow(-2*u+2,2)/2;
      V.pos=e*mp; V.reveal=Math.floor(V.pos)+3; setBar(45+50*u); draw();
      if(u<1) requestAnimationFrame(step); else {V.scan=false;V.head=false;V.reveal=Infinity;draw();res();}
    };
    requestAnimationFrame(step);
  });
}
async function loadBuf(a,kind,chunks,len,b0,b1){
  const out=new Uint8Array(len); let off=0;
  for(let i=0;i<chunks;i++){
    const s=await a.read_chunk(kind,i);
    if(s&&s.error) throw new Error(s.error);
    const bin=atob(s||''); for(let k=0;k<bin.length;k++) out[off+k]=bin.charCodeAt(k);
    off+=bin.length; setBar(b0+(b1-b0)*(i+1)/chunks);
  }
  if(off!==len) throw new Error('lecture incomplète ('+off+' / '+len+' octets)');
  return out;
}
function resetMod(){ V.mod=null;V.mask=null;V.zones=[];V.zi=-1;V.sel=-1;V.dim=true;V.nchg=0;stopScan();drawMM();draw(); }
/* ---------- mise en page : remplit tout l'écran (le canevas s'étire, rien n'est déformé) ---------- */
function T(id,x,y){const e=$(id); if(e) e.style.translate=x+'px '+y+'px';}
function applyLayout(){
  const dx=LAY.dx, dy=LAY.dy;
  $('winctl').style.left=(1505+dx)+'px'; $('hdiag').setAttribute('transform','translate('+dx+',0)');
  $('pl').style.height=(648+dy)+'px';
  document.querySelectorAll('.zLB').forEach(e=>e.style.translate='0px '+dy+'px');
  T('t_sav1',0,dy); T('t_sav2',0,dy); $('gLB').setAttribute('transform','translate(0,'+dy+')');
  $('ph').style.width=(1029+dx)+'px'; $('ph').style.height=(401+dy)+'px';
  $('tbl').style.width=(1017+dx)+'px'; $('tbl').style.height=(317+dy)+'px'; $('rows').style.height=(267+dy)+'px';
  $('pillbox').style.translate=dx+'px 0px'; T('t_pill',dx,0); $('gP').setAttribute('transform','translate('+dx+',0)');
  $('sepB').style.left=(561.5+dx/2)+'px'; $('sepBglow').style.left=(558+dx/2)+'px';
  const mm=$('mm'); mm.style.left=(1005+dx)+'px'; mm.style.height=MMH()+'px'; mm.height=Math.round(MMH()*2); $('mmT').style.left=(1003.5+dx)+'px';
  T('t_hori',dx/4,0); centerHmod();
  $('pj').style.width=(1029+dx)+'px'; $('pj').style.translate='0px '+dy+'px';
  document.querySelectorAll('.zJ').forEach(e=>e.style.translate='0px '+dy+'px');
  $('jdiv').style.width=(995+dx)+'px'; $('barT').style.width=(450+dx)+'px';
  ['t_jt','t_st1','t_st2','t_st3','t_st4','t_prog'].forEach(i=>T(i,0,dy)); T('t_pct',dx,dy);
  $('gJ').setAttribute('transform','translate(0,'+dy+')');
  $('pr').style.translate=dx+'px 0px'; $('pr').style.height=(603+dy)+'px';
  document.querySelectorAll('.zR').forEach(e=>e.style.translate=dx+'px 0px');
  ['t_info','t_k1','t_v1','t_k2','t_v2','t_k3','t_v3','t_k4','t_ok','t_c1','t_c2'].forEach(i=>T(i,dx,0));
  $('gR').setAttribute('transform','translate('+dx+',0)');
  document.querySelectorAll('.zG').forEach(e=>e.style.translate=(dx/2)+'px '+dy+'px'); T('t_gen',dx/2,dy);
  $('gG').setAttribute('transform','translate('+(dx/2)+','+dy+')');
  $('swoosh').style.translate='0px '+dy+'px'; $('swR').setAttribute('transform','translate('+dx+',0)');
  $('toast').style.left=(836+dx/2)+'px'; $('toast').style.top=(890+dy)+'px';
  VIS=Math.max(8,Math.floor((267+dy)/RH)); NV=VIS+2; buildPool(); setBar(LAY.pct||0); drawMM(); draw();
}
/* ---------- stages disponibles selon la base ---------- */
function setAvail(list){
  avail=list;
  [1,2,3].forEach(i=>{
    const on=!list||list.includes('Stage'+i);
    $('b_s'+i).classList.toggle('off',!on); $('t_s'+i).style.opacity=on?1:.4; $('ga'+i).style.opacity=on?1:.3;
  });
  if(list&&list.length&&!list.includes('Stage'+stage)) pick(parseInt(list[0].slice(5)));
  if(list&&!list.length) [1,2,3].forEach(i=>$('chk'+i).classList.remove('on'));
  else if(list) $('chk'+stage).classList.add('on');
}
function pick(n){
  if(avail&&!avail.includes('Stage'+n)){toast('Stage '+n+' : non disponible dans la base pour ce calculateur.');return;}
  stage=n;[1,2,3].forEach(i=>$('chk'+i).classList.toggle('on',i===n));
  $('t_hmod').textContent='Fichier modifié (STAGE '+n+')'; centerHmod();
  $('t_st3').textContent='Application du Stage '+n+'...';
  if(mode==='real'&&(generated||V.mod)&&!busy){ generated=false; resetMod(); [2,3,4].forEach(i=>setStep(i,'pend')); setBar(V.n?15:0); setPill(V.n?'ready':'idle'); $('t_v3').textContent=V.crcOri||'—'; }
}
function centerHmod(){const e=$('t_hmod');const w=e.getBoundingClientRect().width/(parseFloat($('cv').style.zoom)||1);e.style.left=(1125.5+3*LAY.dx/4-w/2)+'px';}
function brandLogo(b){
  const box=$('blogoBox');
  if(!b){box.innerHTML='';return;}
  box.innerHTML='<div style="height:26px;min-width:44px;padding:0 6px;border:2px solid #f2f4f4;border-radius:6px;display:flex;align-items:center;justify-content:center;font-size:15px;font-weight:700;color:#f2f4f4">'+b.slice(0,3).toUpperCase()+'</div>';
}
async function logoFor(b){const box=$('blogoBox'); if(api&&b){try{const d=await api.get_logo(b); if(d&&!d.error){box.innerHTML='<img src="'+d+'" style="max-width:76px;max-height:32px;object-fit:contain">';return;}}catch(e){}} brandLogo(b);}
function fillSelect(sel,items,ph){sel.innerHTML='<option value="">'+ph+'</option>'+items.map(x=>'<option>'+x+'</option>').join('');}
function showBrand(b){$('t_brand').textContent=b||'Choisir une marque'; $('t_brand').style.color=b?'#fff':'#8b9894'; $('t_brand').style.transform=b?'':'translateX(-85px)'; logoFor(b);}
function showEcu(v){$('t_ecu').textContent=v||'Choisir un calculateur'; $('t_ecu').style.color=v?'#fff':'#8b9894';}
/* Analyse d'une marque choisie dans le menu : n'utilise JAMAIS le verrou « busy »
   (l'import et la génération restent toujours disponibles pendant l'analyse). */
let brandReq=0;
async function indexBrand(b,req){
  const a=A(); if(!a||!b) return true;
  let st=await a.index_brand(b); if(!st||st.error||st.done) return true;
  while(st&&!st.error&&!st.done){
    if(req!==brandReq) return false;                       // une autre marque a été choisie entre-temps
    if(!busy&&!imported){ setPill('load'); $('t_pill').textContent=st.total?('Analyse '+b+' '+st.n+'/'+st.total):('Analyse '+b+'…'); }
    await sleep(300); st=await a.index_brand(b);
  }
  if(!busy) setPill(imported?'ready':'idle');
  if(st&&st.error) toast(st.error);
  return req===brandReq;
}
$('selBrand').onchange=async e=>{
  const b=e.target.value; if(e.target.blur) e.target.blur(); showBrand(b); showEcu('');
  const req=++brandReq;
  fillSelect($('selEcu'),[],'—');
  if(!api||!b) return;
  if(!(await indexBrand(b,req))) return;
  let ec=[]; try{ec=await api.get_ecus(b);}catch(err){toast('Erreur : '+err);} if(ec&&ec.error){toast(ec.error);ec=[];}
  if(req!==brandReq) return;                               // réponse périmée : on n'écrase pas la liste de la marque affichée
  fillSelect($('selEcu'),ec,'—');
  if(imported&&!busy&&(!curMatch||curMatch.brand!==b)){ const m=await api.identify(); if(req===brandReq&&m&&m.brand===b) await applyMatch(m,false); else if(!curMatch) setAvail([]); }
};
$('selEcu').onchange=async e=>{
  const v=e.target.value; if(e.target.blur) e.target.blur(); showEcu(v);
  if(!api||!imported||!v) return;
  const m=await api.match($('selBrand').value,v);
  if(m&&m.stages&&m.stages.length) await applyMatch(m,false);
  else { curMatch=null; setAvail([]); setStat('Non trouvé','warn');
    toast(m&&m.status==='ambigu'?'Plusieurs calculateurs '+v+' possibles et aucun numéro dans le fichier : impossible de choisir automatiquement.':'Aucun calculateur '+v+' de la base ne correspond à ce fichier (taille / numéros).'); }
};
async function applyMatch(m,announce=true){
  curMatch=(m&&m.brand)?m:null;
  if(!m||m.error){ if(m&&m.error) toast(m.error); setAvail([]); return; }
  if(m.brand){
    if(![...$('selBrand').options].some(o=>o.value===m.brand)) $('selBrand').insertAdjacentHTML('beforeend','<option>'+m.brand+'</option>');
    $('selBrand').value=m.brand; showBrand(m.brand);
    let ec=[]; try{ec=await api.get_ecus(m.brand);}catch(err){}
    fillSelect($('selEcu'),(ec&&!ec.error)?ec:[],'—'); $('selEcu').value=m.ecu; showEcu(m.ecu);
  }
  const st=m.stages||[];
  setAvail(st);
  const lst=st.map(s=>s.replace('Stage','Stage ')).join(', ');
  if(m.status==='stock'){ setStat('OK','ok'); if(announce) toast('Reconnu : '+m.brand+' · '+m.ecu+' — identique à l’original de la base. Disponible : '+(lst||'aucun stage')+(m.alt?' ('+m.alt+' autre(s) version(s) du même original dans la base)':'')); }
  else if(m.status==='stage'){ setStat('Déjà modifié','warn'); setAvail([]); setPill('idle'); $('t_pill').textContent='Fichier déjà modifié'; $('t_pill').style.color='#f5902f'; toast('Ce fichier est déjà le '+m.file_stage.replace('Stage','Stage ')+' de la base ('+m.brand+' · '+m.ecu+') : modification bloquée.'); }
  else if(m.status==='variante'){ setStat('Variante','neutral'); if(announce) toast('Reconnu par ses numéros : '+m.brand+' · '+m.ecu+' — fichier différent de l’original (VIN/immo…). Disponible : '+(lst||'aucun stage')); }
  else { setStat('Non reconnu','warn'); setAvail([]); setPill('idle'); $('t_pill').textContent='Non reconnu'; $('t_pill').style.color='#f5902f'; toast('Calculateur non reconnu automatiquement — choisissez la marque puis le modèle.'); }
}
async function identifyFlow(){
  const a=A(); let m=await a.identify(), told=false;
  while(m&&m.pending){
    if(!told){ toast('Première analyse de ta base en cours : le fichier sera reconnu automatiquement dès que sa marque sera analysée.'); told=true; }
    setPill('load'); $('t_pill').textContent='Identification '+m.done+'/'+m.total;
    await sleep(700); m=await a.identify();
  }
  setPill('ready');
  await applyMatch(m,true);
}
function idleUI(){
  showBrand(''); showEcu(''); ['v1','v2','v3'].forEach(k=>$('t_'+k).textContent='—'); setStat('—','neutral');
  V.ori=null;V.n=0;V.len=0;resetMod(); [1,2,3,4].forEach(i=>setStep(i,'pend')); setBar(0); setPill('idle'); setAvail(null); pick(1);
}
/* ---------- API (exe) ---------- */
function A(){ if(api) return api; if(window.pywebview&&window.pywebview.api) api=window.pywebview.api; return api; }
function win(c){const a=A(); if(!a) return; try{({min:()=>a.win_min(),max:()=>a.win_max(),close:()=>a.win_close()})[c]();}catch(e){}}
async function chooseBase(){const a=A(); if(!a||busy) return; let st; try{st=await a.choose_base();}catch(e){toast('Erreur : '+e);return;}
  if(st.error){toast(st.error);return;} brands=st.brands||[]; fillSelect($('selBrand'),brands,'—'); toast(st.base?('Base : '+st.base+' — '+brands.length+' marques'):'Aucun dossier choisi');
  if(brands.length){ try{ await a.index_all(); }catch(e){} pollIndex(); }}
let opening=false;
async function importFile(){
  const a=A(); if(!a){toast('Aperçu : lancez HEXANIVO.exe pour importer un fichier.');return;}
  if(busy){toast(V.scan?'Génération en cours : patientez quelques secondes.':'Lecture du fichier en cours : patientez.');return;}
  if(opening) return;
  opening=true; toast('Ouverture de l’explorateur de fichiers…');
  let r; try{ r=await a.import_file(); }catch(e){ opening=false; toast('Import impossible : '+(e&&e.message?e.message:e)); return; }
  opening=false;
  if(!r){ toast('Aucun fichier choisi.'); return; } if(r.error){toast(r.error);return;}
  busy=true; imported=true; generated=false; curMatch=null; resetMod();
  $('t_v1').textContent=midTrunc(r.name,26); $('t_v1').title=r.name;
  $('t_v2').textContent=fmtSize(r.size); $('t_v3').textContent=r.checksum; V.crcOri=r.checksum;
  [1,2,3,4].forEach(i=>setStep(i,'pend')); setStep(1,'run'); setPill('load'); setStat('…','neutral');
  try{ V.ori=await loadBuf(a,'ori',r.chunks,r.size,2,15); }
  catch(e){ busy=false; imported=false; setStep(1,'pend'); setPill('idle'); setBar(0); toast('Lecture impossible : '+e.message); return; }
  V.len=r.size; V.n=Math.ceil(r.size/16); V.base=0; V.pos=0; drawMM(); draw();
  setStep(1,'done'); setBar(15); setAvail([]);
  busy=false; setPill('ready');
  try{ await identifyFlow(); }catch(e){ toast('Identification impossible : '+e); }
  setPill('ready');
}
async function generate(){
  const a=A(); if(!a){toast('Aperçu : lancez HEXANIVO.exe pour générer.');return;}
  if(busy) return;
  const b=$('selBrand').value,e=$('selEcu').value;
  if(!imported||!V.ori){toast('Importez d’abord un fichier ORI / BIN.');return;}
  if(avail&&!avail.length){toast(curMatch&&curMatch.status==='stage'?'Fichier déjà modifié : génération bloquée.':'Aucun stage disponible pour ce fichier dans la base.');return;}
  if(!b||!e){toast('Choisissez la marque et le calculateur.');return;}
  busy=true; generated=false; resetMod(); setPill('run'); [1,2,3,4].forEach(i=>setStep(i,'pend'));
  setStep(1,'done'); setStep(2,'run'); setBar(25);
  let r; try{ r=await a.generate(b,e,'Stage'+stage); }catch(err){ r={error:String(err)}; }
  if(r.error){busy=false; setStep(2,'pend'); setPill('ready'); setBar(15); setStat('Bloqué','bad'); toast('⚠ '+r.error); return;}
  setStep(2,'done'); setStep(3,'run'); setBar(35);
  try{ V.mod=await loadBuf(a,'mod',r.chunks,V.len,35,45); }
  catch(err){ busy=false; V.mod=null; setStep(3,'pend'); setPill('ready'); toast('Lecture du résultat impossible : '+err.message); return; }
  computeMask(); V.dim=false; drawMM();
  await runScan();
  setStep(3,'done'); setStep(4,'run'); setBar(96); await sleep(260); setStep(4,'done'); setBar(100);
  $('t_v3').textContent=r.modified_crc||'—';
  if(r.checksum&&r.checksum.ok) setStat('OK','ok'); else setStat('Checksum à vérifier','warn');
  generated=true; busy=false; setPill('done'); goZone(0);
  toast(V.nchg+' octets modifiés dans '+V.zones.length+' zone(s) — '+(r.checksum?r.checksum.txt:'')+'. Molette pour parcourir, clic sur « Zone » ou flèches ← → pour changer de zone.');
}
async function saveFile(){const a=A(); if(!a){toast('Aperçu : lancez HEXANIVO.exe pour sauvegarder.');return;}
  if(V.scan){stopScan(); await sleep(350);}
  if(!generated){toast(imported?'Générez d’abord la cartographie.':'Importez un fichier puis générez la cartographie.');return;}
  let r; try{ r=await a.save(); }catch(e){toast('Sauvegarde impossible : '+e);return;}
  if(!r) return; if(r.error){toast(r.error);return;}
  toast((r.fallback?'Fenêtre d’enregistrement indisponible — fichier enregistré à côté de l’original : ':'Fichier enregistré : ')+r.path+(r.ok?'  ✓ vérifié':'  ⚠ vérification échouée'));}
function cksInfo(){toast('Checksum vérifié à chaque génération : conservé si le fichier est identique à l’original de la base, signalé sinon.');}
function pillClick(){ if(V.zones.length&&!V.scan) goZone((V.zi+1)%V.zones.length); }
let IX=null;
async function pollIndex(){
  const a=A(); if(!a) return;
  while(true){
    let st; try{ st=await a.index_status(); }catch(e){ return; }
    if(!st||st.error) return;
    IX=st;
    if(!busy&&!imported){ setPill(st.all_done?'idle':'load');
      $('t_pill').textContent= st.all_done?('Base prête : '+st.total+' marques'):('Analyse base '+st.done+'/'+st.total); }
    if(st.all_done) return;
    await sleep(800);
  }
}
async function realBoot(){
  api=window.pywebview.api; idleUI();
  let st; try{ st=await api.state(); }catch(e){ toast('Erreur de démarrage : '+e); return; }
  if(st.error){toast(st.error);return;}
  brands=(st&&st.brands)||[]; fillSelect($('selBrand'),brands,'—');
  if(!brands.length){ toast('Base DIAG2PRO introuvable — clique sur le logo HEXANIVO pour indiquer son dossier.'); $('t_pill').textContent='Base introuvable'; return; }
  try{ await api.index_all(); }catch(e){}
  pollIndex();
}
/* ---------- aperçu (identique à la maquette) ---------- */
const DEMO_ROWS=[
 ['2F 4C 00 14 3E 7A 01 00 64 64 64 64 00 00 1F 85','2F 4C 00 14 3E 7A 01 00 78 78 78 78 00 00 1F 85',[8,9,10,11]],
 ['64 64 64 64 6E 6E 78 8C 9A 9A 9A 9A 8C 78 64 50','64 66 64 64 6E 6E 82 A0 B4 B4 B4 B4 A0 82 6E 5A',[6,7,8,9,10,11,12,13]],
 ['50 50 5A 6E 82 96 A0 A0 A0 96 82 6E 5A 50 46 3C','50 50 5A 6E 82 96 A0 B4 C8 C8 C8 B4 96 82 6E 5A',[7,8,9,10,11]],
 ['3C 46 50 5A 64 6E 78 82 82 78 6E 64 5A 50 46 3C','3C 46 50 5A 64 6E 82 96 96 82 6E 64 5A 50 46 3C',[6,7,8]],
 ['1E 28 32 3C 46 50 5A 64 6E 78 78 6E 64 5A 50 46','1E 28 32 3C 46 50 5A 64 78 82 82 78 6E 64 5A 50',[8,9,10,11]],
 ['00 00 1E 28 32 3C 46 50 5A 64 64 5A 50 46 3C 32','00 00 1E 28 32 3C 46 50 5A 6E 6E 5A 50 46 3C 32',[9,10]],
 ['14 1E 28 32 3C 46 50 5A 5A 50 46 3C 32 28 1E 14','14 1E 28 32 3C 46 50 64 64 50 46 3C 32 28 1E 14',[7,8]],
 ['00 00 00 1E 28 32 3C 46 50 50 46 3C 32 28 1E 00','00 00 00 1E 28 32 3C 46 50 50 46 3C 32 28 1E 00',[]]];
function demoBoot(){
  fillSelect($('selBrand'),['Audi'],'—'); $('selBrand').value='Audi'; showBrand('Audi');
  fillSelect($('selEcu'),['Bosch MED17.1.62'],'—'); $('selEcu').value='Bosch MED17.1.62'; showEcu('Bosch MED17.1.62');
  const n=DEMO_ROWS.length; V.ori=new Uint8Array(n*16); V.mod=new Uint8Array(n*16); V.mask=new Uint8Array(n*16);
  DEMO_ROWS.forEach((r,i)=>{ const o=r[0].split(' '),m=r[1].split(' ');
    for(let j=0;j<16;j++){V.ori[i*16+j]=parseInt(o[j],16);V.mod[i*16+j]=parseInt(m[j],16);} r[2].forEach(j=>V.mask[i*16+j]=1); });
  V.base=0x3A0; V.len=n*16; V.n=n; V.pos=0; V.sel=3; V.dim=false; V.reveal=Infinity; drawMM(); draw();
  setStep(1,'done');setStep(2,'done');setStep(3,'run');setStep(4,'pend'); setBar(72); setPill('run'); setStat('OK','ok'); pick(1);
}
LAY.ready=true; applyLayout();
