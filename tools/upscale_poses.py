import torch, torch.nn as nn, torch.nn.functional as F, numpy as np, glob, os, sys
from PIL import Image
class RDB(nn.Module):
    def __init__(s, f=64, g=32):
        super().__init__()
        s.conv1=nn.Conv2d(f,g,3,1,1); s.conv2=nn.Conv2d(f+g,g,3,1,1); s.conv3=nn.Conv2d(f+2*g,g,3,1,1)
        s.conv4=nn.Conv2d(f+3*g,g,3,1,1); s.conv5=nn.Conv2d(f+4*g,f,3,1,1); s.l=nn.LeakyReLU(0.2,True)
    def forward(s,x):
        x1=s.l(s.conv1(x)); x2=s.l(s.conv2(torch.cat((x,x1),1))); x3=s.l(s.conv3(torch.cat((x,x1,x2),1)))
        x4=s.l(s.conv4(torch.cat((x,x1,x2,x3),1))); return s.conv5(torch.cat((x,x1,x2,x3,x4),1))*0.2+x
class RRDB(nn.Module):
    def __init__(s,f=64,g=32): super().__init__(); s.rdb1=RDB(f,g); s.rdb2=RDB(f,g); s.rdb3=RDB(f,g)
    def forward(s,x): return s.rdb3(s.rdb2(s.rdb1(x)))*0.2+x
class Net(nn.Module):
    def __init__(s,nb=6,f=64):
        super().__init__(); s.conv_first=nn.Conv2d(3,f,3,1,1); s.body=nn.Sequential(*[RRDB(f) for _ in range(nb)])
        s.conv_body=nn.Conv2d(f,f,3,1,1); s.conv_up1=nn.Conv2d(f,f,3,1,1); s.conv_up2=nn.Conv2d(f,f,3,1,1)
        s.conv_hr=nn.Conv2d(f,f,3,1,1); s.conv_last=nn.Conv2d(f,3,3,1,1); s.l=nn.LeakyReLU(0.2,True)
    def forward(s,x):
        fe=s.conv_first(x); fe=fe+s.conv_body(s.body(fe))
        fe=s.l(s.conv_up1(F.interpolate(fe,scale_factor=2,mode='nearest')))
        fe=s.l(s.conv_up2(F.interpolate(fe,scale_factor=2,mode='nearest')))
        return s.conv_last(s.l(s.conv_hr(fe)))
torch.set_num_threads(2)
m=Net(); sd=torch.load('anime6b.pth',map_location='cpu'); m.load_state_dict(sd.get('params_ema',sd)); m.eval()
def up(rgb):
    t=torch.from_numpy(rgb.astype(np.float32)/255).permute(2,0,1)[None]
    with torch.no_grad(): o=m(t).clamp(0,1)[0].permute(1,2,0).numpy()
    return (o*255+0.5).astype(np.uint8)
dst=sys.argv[1]; os.makedirs(dst,exist_ok=True)
for f in sorted(glob.glob('out/*.png')):
    a=np.array(Image.open(f).convert('RGBA')); p=8
    a=np.pad(a,((p,p),(p,p),(0,0)))
    rgb=up(a[...,:3]); al=up(np.repeat(a[...,3:],3,2))[...,0]
    im=Image.fromarray(np.dstack([rgb,al])[4*p:-4*p,4*p:-4*p])
    im=im.resize((round(im.width*720/im.height),720),Image.LANCZOS)  # 4x then down to 720 tall
    im.save(os.path.join(dst,os.path.basename(f)),optimize=True); print(os.path.basename(f),im.size,flush=True)
