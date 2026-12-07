import os
os.environ["PLAYWRIGHT_BROWSERS_PATH"]="/opt/pw-browsers"
from playwright.sync_api import sync_playwright
HERE=os.path.dirname(os.path.abspath(__file__))
STUB=r"""
(function(){
 const N=2*1048576, ori=new Uint8Array(N); for(let i=0;i<N;i++) ori[i]=(i*7+(i>>9))&255;
 const mod=ori.slice(); const zones=[[0x42000,0x42380,3],[0x5A010,0x5A0F0,2],[0x7C040,0x7C080,1],[0x1C0000,0x1C0040,1]];
 zones.forEach(([a,b,s])=>{for(let i=a;i<b;i+=s) mod[i]=(mod[i]+0x14)&255;});
 const b64=(u)=>{let s='';for(let i=0;i<u.length;i+=32768)s+=String.fromCharCode.apply(null,u.subarray(i,i+32768));return btoa(s);};
 const C=1<<20; window.__saved=0;
 window.pywebview={api:{
  state:()=>Promise.resolve({base:'C:\\DIAG2PRO',brands:['Audi','BMW','Peugeot']}),
  choose_base:()=>Promise.resolve({base:'C:\\DIAG2PRO',brands:['Audi','BMW']}),
  get_ecus:b=>Promise.resolve(['Bosch MED17.1.62','EDC17CP14']),
  get_logo:b=>Promise.resolve(null),
  import_file:()=>Promise.resolve({name:'Audi_A3_2.0_TFSI_2010_147KW_Bosch_0261S06412_1037512345_ORIGINAL.bin',size:N,checksum:'A1B4C3D7',brand:'Audi',ecu:'Bosch MED17.1.62',origine:'stock',chunks:2}),
  read_chunk:(k,i)=>Promise.resolve(b64((k==='ori'?ori:mod).subarray(i*C,(i+1)*C))),
  generate:()=>Promise.resolve({ok:true,stage:'Stage1',changed:1,pct:0.1,checksum:{ok:true,txt:'OK'},rows:[],chunks:2,modified_crc:'9F02C1AA'}),
  save:()=>{window.__saved++;return Promise.resolve({ok:true,path:'C:\\Clients\\Audi_A3_HEXANIVO_Stage1.bin',fallback:false});},
  win_min:()=>Promise.resolve(),win_max:()=>Promise.resolve(),win_close:()=>Promise.resolve()}};
 window.addEventListener('DOMContentLoaded',()=>setTimeout(()=>window.dispatchEvent(new Event('pywebviewready')),50));
})();
"""
with sync_playwright() as p:
    b=p.chromium.launch(); pg=b.new_page(viewport={"width":1920,"height":1032})
    errs=[]; pg.on("pageerror",lambda e:errs.append(str(e))); pg.on("console",lambda m: m.type=="error" and errs.append(m.text))
    pg.add_init_script(STUB); pg.goto("file://"+os.path.join(HERE,"hexanivo.html")); pg.wait_for_timeout(700)
    pg.evaluate("importFile()"); pg.wait_for_timeout(1500); pg.screenshot(path="t1_import.png")
    pg.mouse.move(900,400); pg.mouse.wheel(0,3000); pg.wait_for_timeout(300); pg.screenshot(path="t2_wheel.png")
    print("pos after wheel:", pg.evaluate("V.pos"), "rows:", pg.evaluate("V.n"))
    pg.evaluate("setTimeout(generate,0)"); pg.wait_for_timeout(3200); pg.screenshot(path="t3_scan.png")
    print("scanning:", pg.evaluate("V.scan"), "pos:", round(pg.evaluate("V.pos")))
    pg.wait_for_timeout(6000); pg.screenshot(path="t4_done.png")
    print("generated:", pg.evaluate("generated"), "zones:", pg.evaluate("V.zones.length"), "nchg:", pg.evaluate("V.nchg"), "zone0:", pg.evaluate("JSON.stringify(V.zones[0])"), "pos:", pg.evaluate("V.pos"))
    pg.evaluate("pillClick()"); pg.wait_for_timeout(700); pg.screenshot(path="t5_zone2.png")
    pg.evaluate("saveFile()"); pg.wait_for_timeout(400); print("save calls:", pg.evaluate("window.__saved")); pg.screenshot(path="t6_save.png")
    pg.evaluate("pick(2)"); pg.wait_for_timeout(200); print("after stage change generated:", pg.evaluate("generated"), "mod:", pg.evaluate("V.mod===null"))
    print("errors:", errs)
    b.close()
