import os, base64, json
os.environ["PLAYWRIGHT_BROWSERS_PATH"]="/opt/pw-browsers"
from playwright.sync_api import sync_playwright
HERE=os.path.dirname(os.path.abspath(__file__))
LOGO="data:image/png;base64,"+base64.b64encode(open("/home/claude/mk/logos/BMW.png","rb").read()).decode()
STUB=r"""
(function(){
 const N=2*1048576, ori=new Uint8Array(N); for(let i=0;i<N;i++) ori[i]=(i*7+(i>>9))&255;
 const mod=ori.slice(); [[0x42000,0x42380,3],[0x5A010,0x5A0F0,2]].forEach(([a,b,s])=>{for(let i=a;i<b;i+=s) mod[i]=(mod[i]+0x14)&255;});
 const b64=(u)=>{let s='';for(let i=0;i<u.length;i+=32768)s+=String.fromCharCode.apply(null,u.subarray(i,i+32768));return btoa(s);};
 const C=1<<20; let idx=0;
 window.pywebview={api:{
  state:()=>Promise.resolve({base:'C:\\DIAG2PRO',brands:['Audi','BMW','Mini','Peugeot']}),
  choose_base:()=>Promise.resolve({base:'C:\\DIAG2PRO',brands:['BMW']}),
  index_brand:b=>{idx=Math.min(2524,idx+700);return Promise.resolve({done:idx>=2524,n:idx,total:2524});},
  get_ecus:b=>Promise.resolve(['Bosch EDC16C31','Bosch EDC17C06','Bosch EDC17CP02','Siemens MSD80','Siemens MS43.0']),
  get_logo:b=>Promise.resolve(b==='BMW'?'%LOGO%':null),
  import_file:()=>Promise.resolve({name:'BMW_320d_E90_2008_EDC17C06_client.bin',size:N,checksum:'A1B4C3D7',chunks:2}),
  identify:()=>Promise.resolve({brand:'BMW',gkey:'x',ecu:'Bosch EDC17C06',status:'stock',how:'exact',alt:0,stages:['Stage1'],ref:'x.Original'}),
  match:(b,e)=>Promise.resolve({stages:[]}),
  read_chunk:(k,i)=>Promise.resolve(b64((k==='ori'?ori:mod).subarray(i*C,(i+1)*C))),
  generate:()=>Promise.resolve({ok:true,stage:'Stage1',changed:1,pct:0.1,checksum:{ok:true,txt:'checksum conservé'},rows:[],chunks:2,modified_crc:'9F02C1AA'}),
  save:()=>Promise.resolve({ok:true,path:'C:\\out.bin'}),
  win_min:()=>0,win_max:()=>0,win_close:()=>0,win_full:()=>0}};
 window.addEventListener('DOMContentLoaded',()=>setTimeout(()=>window.dispatchEvent(new Event('pywebviewready')),50));
})();
""".replace("%LOGO%",LOGO)
with sync_playwright() as p:
    b=p.chromium.launch(); errs=[]
    for (w,h,name) in [(1920,1032,"r_1920x1032"),(1920,1160,"r_1920x1160"),(1366,728,"r_1366x728"),(2560,1040,"r_2560x1040")]:
        pg=b.new_page(viewport={"width":w,"height":h})
        pg.on("pageerror",lambda e:errs.append(str(e)))
        pg.add_init_script(STUB); pg.goto("file://"+os.path.join(HERE,"hexanivo.html")); pg.wait_for_timeout(700)
        pg.evaluate("importFile()"); pg.wait_for_timeout(600)
        if name=="r_1920x1032":
            pg.screenshot(path="r_import.png")
            pg.evaluate("pick(2)"); pg.wait_for_timeout(200); print("après clic Stage 2 (grisé) -> stage =", pg.evaluate("stage"), "| avail", pg.evaluate("avail"))
            pg.evaluate("setTimeout(generate,0)"); pg.wait_for_timeout(9000)
        pg.screenshot(path=name+".png"); pg.close()
    print("erreurs:", errs)
    b.close()
