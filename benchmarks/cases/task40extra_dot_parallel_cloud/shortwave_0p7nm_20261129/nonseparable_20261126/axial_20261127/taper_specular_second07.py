"""Separate the specular intermediate contribution to second-scatter amplitude."""
import json
from pathlib import Path
import numpy as np
from numpy.polynomial.legendre import leggauss,legvander,Legendre
from scipy.interpolate import BarycentricInterpolator
from born2_taper_continuum07 import evaluate,H,dh,k,orders,Fourier,output_setup
from consolidate_taper_spectral07 import load,co,rel

def avg(tag):
    d=load(tag);p,nx,ny,nz=[d[x] for x in ('p','nx','ny','nz')]
    assert d['carrier']==1
    g,w=leggauss(p+7)
    poly=BarycentricInterpolator(np.r_[-1.,Legendre.basis(p).deriv().roots(),1.],np.eye(p+1),axis=0,rng=0)(g)
    L=legvander(g,p-1)
    nu=w@poly/2
    nu[0]+=nu[p]
    leg=w@L/2
    with np.load(tag+'.npz') as f: u=f['u']
    dims=[nz*p+1]*2+[nz*p]
    shape=lambda j:(nx,p,ny,p,dims[j])
    cut=np.cumsum([np.prod(shape(i)) for i in range(3)])[:-1]
    mean=[]
    for j,V in enumerate(np.split(u,cut)):
        sm=V.reshape(shape(j)).mean(axis=(0,2))
        zi=np.arange(nz)[:,None]*p+np.arange(p+(j<2))
        vt=np.einsum('ijz,i,j->z',sm,leg if j==0 else nu[:p],leg if j==1 else nu[:p])
        mean.append(np.einsum('qa,ba->bq',poly if j<2 else L,vt[zi],optimize=False).ravel())
    z=H/nz*(np.arange(nz)[:,None]+(g+1)/2)
    dz=w*H/(2*nz)
    return z.ravel(),np.tile(dz,nz),np.array(mean).T

def main():
    ar=[avg('taper_eta_'+x) for x in ('125','25','5','1')]
    t=np.array([.125,.25,.5,1.])
    z,w=ar[0][:2]
    amp=Fourier(orders,z)
    WT,WB,Y,Yb=output_setup(orders,z)
    f=load('taper_spectral_continuum_receipt07')
    all_fe=load('taper_contrast_observe07')
    obs=np.array([co([[all_fe[str(e)]['outputs'][str(tgt)][p]['analytic_volume']
                           for tgt in orders] for p in ('R','T')])/e for e in t])
    _,b2,piece=evaluate(56,96,5,classify=True)
    B0=piece['specular']
    out={}
    enc=lambda x:np.stack((x.real,x.imag),axis=-1).tolist()
    for n in (3,4):
        iw=np.linalg.inv(t[:n,None]**np.arange(n)[None,:])[1]
        E1=sum(wi*a[2] for wi,a in zip(iw,ar))
        bs=lambda W,Y:1j*k*dh/2*np.einsum('mpzc,mz,zc,z->mp',W,amp,E1,w,optimize=False)/Y
        v=np.array([bs(WT,Y),bs(WB,Yb)])
        all2=np.einsum('t,tpsx->psx',iw,obs[:n])
        # Signed projection of each sub-error on the total error; not a power fraction.
        tot=all2-b2; specerr=v-B0
        frac=np.sum((tot.conj()*specerr).real,axis=-1)/np.sum(abs(tot)**2,axis=-1)
        key=str(n)
        out[key]=dict(specular_second_rel=rel(v,B0).tolist(), second_rel=rel(all2,b2).tolist(),
                      spec_error_signed_projection_on_total_error=frac.tolist(),
                      specular_FE=enc(v),specular_continuum=enc(B0))
        print(n,'specular rel',np.round(100*rel(v,B0),4),'fraction',np.round(frac,4),flush=True)
    Path('taper_specular_second07.json').write_text(json.dumps(out,indent=2))

if __name__=='__main__':main()
