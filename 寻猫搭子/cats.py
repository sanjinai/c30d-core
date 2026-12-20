"""Local MeowID-Base ONNX inference. No external requests and no photo storage."""
from io import BytesIO
from pathlib import Path
import threading
import hashlib
import time
import numpy as np
import onnxruntime as ort
from PIL import Image, ImageOps
from fetch_models import files, root, sha

ort.disable_telemetry_events()
MEAN=np.array([.485,.456,.406],np.float32)
STD=np.array([.229,.224,.225],np.float32)
# Official PetFace tight 3-point eye and mouth template.
TEMPLATE=np.array([[56.,114.75322978],[168.,114.58009847],[111.740299225,183.47177633]])*256/224

def tensor(img):
    x=(np.asarray(img,dtype=np.float32)/255-MEAN)/STD
    return np.ascontiguousarray(x.transpose(2,0,1)[None])

def square(img):
    w,h=img.size
    scale=292/min(w,h)
    img=img.resize((max(292,int(w*scale)),max(292,int(h*scale))), Image.Resampling.BICUBIC)
    x,y=round((img.width-256)/2),round((img.height-256)/2)
    return img.crop((x,y,x+256,y+256))

def align(img,pts):
    # Solve for rotation plus uniform scale in the complex plane.
    src=pts[:3,0].astype(float)+1j*pts[:3,1]
    dst=TEMPLATE[:,0]+1j*TEMPLATE[:,1]
    centered=src-src.mean()
    a=np.vdot(centered,dst-dst.mean())/np.vdot(centered,centered)
    if abs(a)<1e-6: raise ValueError('无法对齐猫脸')
    z=1/a
    off=src.mean()-z*dst.mean()
    return img.transform((256,256),Image.Transform.AFFINE,
                         (z.real,-z.imag,off.real,z.imag,z.real,off.imag),
                         resample=Image.Resampling.BICUBIC)

def decode(buf):
    with Image.open(BytesIO(buf)) as image:
        if image.width*image.height>25_000_000 or min(image.size)<36:
            raise ValueError('图片过大或过小')
        image=ImageOps.exif_transpose(image).convert('RGB')
        image.thumbnail((1440,1440))
        return image

class Matcher:
    def __init__(self):
        opts=ort.SessionOptions()
        opts.intra_op_num_threads=4
        opts.inter_op_num_threads=1
        opts.add_session_config_entry('session.intra_op.allow_spinning','0')
        def session(name):
            f=root/name
            if not f.is_file() or f.stat().st_size!=files[name][0] or sha(f)!=files[name][1]:
                raise RuntimeError('模型未就绪')
            return ort.InferenceSession(str(f),opts,providers=['CPUExecutionProvider'])
        self.pose=session("ecpose.onnx")
        self.id=session("meowid_base.onnx")

    def faces(self,img):
        x=tensor(img.resize((640,640),Image.Resampling.BILINEAR))
        scores,labels,points=self.pose.run(['scores','labels','keypoints'],
                {'images':x,'orig_target_sizes':np.array([img.size],np.float32)})
        results=[]
        for i in np.argsort(-scores[0]):
            score=float(scores[0,i])
            if score<.4: break
            if labels[0,i]!=1: continue
            pts=points[0,i].reshape(-1,2)
            if not np.isfinite(pts).all(): continue
            dist=float(np.linalg.norm(pts[1]-pts[0]))
            cx,cy=pts[:2].mean(0)
            if dist<8 or not (0<cx<img.width and 0<cy<img.height): continue
            if any(np.linalg.norm(pts[:2].mean(0)-p[:2].mean(0))<.7*dist for _,p in results): continue
            results.append((score,pts))
            if len(results)>=3: break
        return results

    def encode(self,img,pts=None):
        body=tensor(square(img))
        face=tensor(align(img,pts)) if pts is not None else np.zeros_like(body)
        out=self.id.run(['body_embeddings','face_embeddings'],{'body_images':body,'face_images':face})
        return tuple(x[0]/max(np.linalg.norm(x[0]),1e-9) for x in out)

    def ref(self,img):
        faces=self.faces(img)
        if not faces:
            raise ValueError('参考照未识别到清晰猫脸，请选正面单猫照')
        if len(faces)>1: raise ValueError('参考照里有多只猫，请只保留目标猫')
        score,pts=faces[0]
        return self.encode(img,pts),score

    def query(self,img,ref,boxes=()):
        candidates=[]
        for conf,pts in self.faces(img):
            cx,cy=pts[:2].mean(0)
            d=float(np.linalg.norm(pts[1]-pts[0]))
            rect=[max(0,int(cx-1.32*d)),max(0,int(cy-1.35*d)),
                  min(img.width,int(cx+1.32*d)),min(img.height,int(cy+1.2*d))]
            _,face=self.encode(img,pts)
            candidates.append((float(face@ref[1]),'face',rect,conf))
        if not candidates:
            for label,conf,x,y,w,h in boxes[:8]:
                if label!='cat' or conf<.40 or min(w,h)<48: continue
                rect=[max(0,x),max(0,y),min(img.width,x+w),min(img.height,y+h)]
                body,_=self.encode(img.crop(rect))
                candidates.append((float(body@ref[0]),'body',rect,conf))
                if len(candidates)>=3: break
        if not candidates: return {'state':'none'}
        sim,route,rect,conf=max(candidates)
        # These are conservative UI heuristics, not probabilities or identity proofs.
        state='uncertain'
        if route=='face' and conf>=.55:
            if sim>=.60: state='possible'
            elif sim<.27: state='different'
        return dict(state=state,score=round(sim,3),route=route,rect=rect,confidence=round(conf,3),count=len(candidates))
