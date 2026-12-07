import os, json
os.environ["PLAYWRIGHT_BROWSERS_PATH"]="/opt/pw-browsers"
from playwright.sync_api import sync_playwright
HERE=os.path.dirname(os.path.abspath(__file__))
def rows(n,base,chg=False):
    out=[]
    for i in range(n):
        a=base+16*i; o=["%02X"%((a+j*7)%256) for j in range(16)]
        m=list(o); flags=[False]*16
        if chg and i%2==0:
            for j in range(5,10): m[j]="%02X"%((int(o[j],16)+0x14)%256); flags[j]=True
        out.append({"addr":"0x%06X"%a,"cells":[{"o":o[j],"m":m[j],"chg":flags[j]} for j in range(16)]})
    return out
STUB="""
window.__R=%s; window.__G=%s;
window.pywebview={api:{
 state:()=>Promise.resolve({base:'C:\\\\DIAG2PRO',brands:['Audi','BMW','Peugeot','Renault','Volkswagen']}),
 choose_base:()=>Promise.resolve({base:'C:\\\\DIAG2PRO',brands:['Audi','BMW']}),
 get_ecus:b=>Promise.resolve(b==='Audi'?['Bosch MED17.1.62','EDC17CP14']:['EDC16C34']),
 get_logo:b=>Promise.resolve(null),
 import_file:()=>Promise.resolve({name:'Audi_A3_2.0_TFSI_2010_147KW_Bosch_0261S06412_1037512345_ORIGINAL.bin',size:2097152,checksum:'A1B4C3D7',brand:'Audi',ecu:'Bosch MED17.1.62',origine:'stock',preview:window.__R}),
 generate:()=>Promise.resolve({ok:true,stage:'Stage2',changed:7342,pct:0.35,checksum:{ok:true,txt:'OK — checksum conservé'},rows:window.__G,modified_crc:'9F02C1AA'}),
 save:()=>Promise.resolve({ok:true,path:'C:\\\\out.bin'}),
 win_min:()=>Promise.resolve(),win_max:()=>Promise.resolve(),win_close:()=>Promise.resolve()
}};
window.addEventListener('DOMContentLoaded',()=>setTimeout(()=>window.dispatchEvent(new Event('pywebviewready')),50));
""" % (json.dumps(rows(64,0)), json.dumps(rows(20,0x42A0,True)))
with sync_playwright() as p:
    b=p.chromium.launch(); pg=b.new_page(viewport={"width":1920,"height":1032})
    pg.add_init_script(STUB); pg.goto("file://"+os.path.join(HERE,"hexanivo.html")); pg.wait_for_timeout(900)
    pg.screenshot(path="s1_idle.png")
    pg.evaluate("importFile()"); pg.wait_for_timeout(700); pg.screenshot(path="s2_import.png")
    pg.evaluate("pick(2)"); pg.evaluate("generate()"); pg.wait_for_timeout(1800); pg.screenshot(path="s3_gen.png")
    pg.set_viewport_size({"width":1366,"height":728}); pg.wait_for_timeout(400); pg.screenshot(path="s4_small.png")
    b.close()
print("ok")
