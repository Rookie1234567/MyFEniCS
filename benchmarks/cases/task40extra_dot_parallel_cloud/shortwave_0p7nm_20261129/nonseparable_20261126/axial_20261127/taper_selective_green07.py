"""Replace only erroneous outgoing physical harmonics of the FE interior field.
The repair uses the saved FE source, not any continuum reference coefficients.
"""
import sys,json
from pathlib import Path
import numpy as np
from born2_taper_continuum07 import Fourier,output_setup,orders,dh,k
from taper_spectral_vie07 import setup
from taper_intermediate07 import fe,TARGET,enc,load,co

def run(tag,M,quad,radius,center=0,row=-46):
    chosen=np.array([(m,n) for m in range(center-2-radius,center+3+radius) for n in range(row-radius,row+1+radius)])
    z,w,nz,p,S,old=fe(tag,[M],selected=chosen,quad=quad)
    # Reuse the verified planar Green application on the specified sparse mode list.
    a=setup(0,nz,p,1.)
    assert np.max(abs(z-a['z']))<1e-13
    new=a['green'](S.copy(),chosen)
    D=new-old
    Wt,Wb,Y,Yb=output_setup(orders,z)
    def read(d):
        out=[]
        for W,y in ((Wt,Y),(Wb,Yb)):
            out.append(np.array([1j*k*dh/2*np.einsum('pzc,mz,mzc,z->p',W[l],Fourier(i-chosen,z),d,w,optimize=False)/y[l] for l,i in enumerate(orders)]))
        return np.array(out)
    # Update coupling amongst the corrected modes only. No reference solution on RHS.
    G=dh*Fourier((chosen[:,None]-chosen).reshape(-1,2),z).reshape(len(chosen),len(chosen),len(z))
    def restricted_source(E):return np.einsum('imz,mzc->izc',G,E,optimize=False)
    first=read(D)
    e=D.copy()
    for j in range(9):e=D+a['green'](restricted_source(e),chosen)
    residual=np.linalg.norm(e-D-a['green'](restricted_source(e),chosen))/np.linalg.norm(D)
    fixed=read(e)
    r0=np.linalg.norm(S[np.where(np.all(chosen==TARGET,axis=1))[0][0]]) if TARGET in map(tuple,chosen) else 0
    return dict(chosen=chosen.tolist(),first=enc(first).tolist(),fixed=enc(fixed).tolist(),residual=residual,
                source_norm_at_target=r0)

if __name__=='__main__':
    tag,M,quad,radius,*custom=sys.argv[1:]
    d=run(tag,int(M),int(quad),int(radius),*map(int,custom))
    Path(f'taper_selective_green07_{tag}_{M}_{quad}_{radius}'+('_'+'_'.join(custom) if custom else '')+'.json').write_text(json.dumps(d,indent=2))
    idx=0
    r=co(load('taper_spectral_vie07_56_96_5')['history'][-1]['full_selected'])[0,idx]
    if tag=='taper_eta_1':v=co(load('taper_contrast_observe07')['1.0']['outputs'][str(TARGET)]['R']['analytic_volume'])
    else:v=co(load('taper_axis_refinement07')[tag]['weakest_target_R']['analytic_volume'])
    norm=lambda x:np.linalg.norm(x)/np.linalg.norm(r)
    print(tag,M,quad,radius,'errors raw,one-pass,subspace',norm(v-r),norm(v+co(d['first'])[0,idx]-r),
          norm(v+co(d['fixed'])[0,idx]-r), 'residual',d['residual'],flush=True)
