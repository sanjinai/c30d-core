"""Resume the two official ONNX files, checking length and SHA256 before use."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import hashlib, subprocess, time

root = Path(__file__).resolve().parent / "models"
root.mkdir(exist_ok=True)
BASE = 'https://huggingface.co/RicePasteM/MeowID-Base/resolve/main/artifacts/MeowID-Base/'
files = {
    "ecpose.onnx": (206329407,"aed358530fd8d0769c1dad678272c169dc3ba12c3c54b2979ead24eefd758d67"),
    "meowid_base.onnx": (702866655,"16bc4ab78aba82b531326ca7be5623d0fcbbabccd4fc89afd32adaaf2b316edd"),
}

def sha(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, "sha256").hexdigest()

def part(job):
    name,i,n=job
    target=root/f"{name}.{i}.part"
    if target.exists() and target.stat().st_size==n: return target
    for retry in range(4):
        res=subprocess.run(['curl','-fsSL','--http1.1','--connect-timeout','12','--max-time','80','-r',f'{i}-{i+n-1}','-o',str(target),'-w','%{response_code}',BASE+name+'?download=true'],capture_output=True,text=True)
        if res.returncode==0 and res.stdout=='206' and target.stat().st_size==n: return target
        time.sleep(1+retry)
    raise RuntimeError((name,i,res.returncode,res.stdout))

def fetch():
    jobs=[]
    step=8*1024*1024
    for name,(size,want) in files.items():
        f=root/name
        if f.is_file() and f.stat().st_size==size and sha(f)==want: continue
        jobs.extend((name,i,min(size-i,step)) for i in range(0,size,step))
    with ThreadPoolExecutor(max_workers=6) as pool:
        paths=[pool.submit(part,job) for job in jobs]
        for name,(size,want) in files.items():
            parts=[p for j,p in zip(jobs,paths) if j[0]==name]
            if not parts: continue
            tmp=root/(name+'.assembling')
            with tmp.open('wb') as out:
                for k,p in enumerate(parts):
                    out.write(p.result().read_bytes())
                    if k%10==0: print(name,k+1,'/',len(parts),flush=True)
            if sha(tmp)!=want: raise RuntimeError('SHA256 mismatch: '+name)
            tmp.replace(root/name)
            print(name,'verified',flush=True)
            for p in parts: p.result().unlink()
if __name__=='__main__': fetch()
