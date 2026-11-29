"""Closed complex last-scatter audit for one target; no new fine FE solves."""
import sys,json
from pathlib import Path
import numpy as np
from scipy.fft import fft2
from scipy.interpolate import BarycentricInterpolator
from numpy.polynomial.legendre import leggauss,legvander,Legendre
from born2_taper_continuum07 import P,H,k,dh,params,Fourier,output_setup,plane
from taper_spectral_vie07 import setup
from consolidate_taper_spectral07 import load,co

TARGET=(-1,-46)
def enc(x): return np.stack((x.real,x.imag),axis=-1)
def terms(ij,z,w,E,WT,WB,Y,Yb):
    J=dh*Fourier(np.asarray(TARGET)-ij,z)[:,:,None]*E
    return np.stack([1j*k/2*np.einsum('pzc,mzc,z->mp',W,J,w,optimize=False)/y
                     for W,y in ((WT,Y),(WB,Yb))],axis=1)

def reference(M,nz,p,first_scattered=False):
    a=setup(M,nz,p)
    src=a.pop('src')
    a.pop('u')
    mid=a['mid']
    for i in range(1 if first_scattered else 9):
        u=a['green'](src);u[mid]+=a['U0']
        src=a['convolve'](u)
    if first_scattered:u[mid]-=a['U0']
    else:assert np.linalg.norm(a['coeff'](src)[:,0]-ref_expected(M,nz,p))/np.linalg.norm(ref_expected(M,nz,p))<1e-9
    del src
    z,w,ij=a['z'],a['w'],a['ij']
    W=output_setup([TARGET],z)
    C=np.vstack([terms(ij[j:j+128],z,w,u[j:j+128],*(v[0] for v in W)) for j in range(0,len(ij),128)])
    np.savez(f'intermediate_ref_{M}_{nz}_{p}'+('_b2' if first_scattered else '')+'.npz',ij=ij,coef=C)
    print('reference',M,C.sum(0),flush=True)

def ref_expected(M,nz,p):
    return co(load(f'taper_spectral_vie07_{M}_{nz}_{p}')['history'][-1]['full_selected'])[:,0]

def fe(tag,cutoffs,derivative=False,selected=None,quad=None):
    d=load(tag)
    p,nx,ny,nz=[d[x] for x in ('p','nx','ny','nz')]
    assert d['carrier']==1 and d.get('taper_y_offset_nm',0)==0
    g,w=leggauss(quad or max(9,p+5))
    ph=lambda g:BarycentricInterpolator(np.r_[-1.,Legendre.basis(p).deriv().roots(),1.],np.eye(p+1),axis=0,rng=0)(g)
    poly=ph(g);L=legvander(g,p-1)
    zg=H/nz*(np.arange(nz)[:,None]+(g+1)/2)
    z=zg.ravel()
    zw=np.tile(w*H/(2*nz),nz)
    W=tuple(v[0] for v in output_setup([TARGET],z))
    if derivative:
        t=np.array([.125,.25,.5,1.])
        deriv=np.linalg.inv(t[:,None]**np.arange(4)[None,:])[1]
        u=None
        for i,lab in enumerate(('125','25','5','1')):
            with np.load('taper_eta_'+lab+'.npz') as f:
                v=f['u']
            if u is None:u=deriv[i]*v
            else:u+=deriv[i]*v
        del v
    else:
        with np.load(tag+'.npz') as f:u=f['u']
    shape=lambda j:(nx,p,ny,p,nz*p+(j<2))
    slices=np.cumsum([np.prod(shape(i)) for i in range(3)])[:-1]
    ub=[fft2(v.reshape(shape(j)),axes=(0,2),norm='forward') for j,v in enumerate(np.split(u,slices))]
    del u
    def lateral(N,axis,M):
        ga,wa=leggauss(max(30,2*p+M//N+8))
        m=axis
        factor=np.exp(-2j*np.pi*m[:,None]/N*((ga+1)/2))*np.exp(1j*np.pi*m[:,None])*wa/2
        nod=factor@ph(ga)
        # Upper local node is coefficient 0 of the next cell.
        nod[:,0]+=nod[:,p]*np.exp(2j*np.pi*m/N)
        return [factor@legvander(ga,p-1),nod[:,:p]]
    M=max(cutoffs)
    mode=np.arange(-M,M+1)
    xx,yy=np.meshgrid(mode,mode,indexing='ij')
    ij=np.column_stack((xx.ravel(),yy.ravel()))
    ax,ay=lateral(nx,mode,M),lateral(ny,mode,M)
    where=[np.arange(nz)[:,None]*p+np.arange(p+(j<2)) for j in range(3)]
    C=[]
    if selected is not None:
        selected=np.asarray(selected)
        S=np.zeros((len(selected),len(z),3),complex)
        Fsaved=np.zeros_like(S)
    for j0 in range(0,len(ij),128):
        j=ij[j0:j0+128];m,n=j.T
        E=[]
        for c,U in enumerate(ub):
            q=U[m%nx,:,n%ny,:,:]
            q=np.einsum('mijz,mi,mj->mz',q,ax[int(c!=0)][m+M],ay[int(c!=1)][n+M],optimize=False)
            E.append(np.einsum('mza,qa->mzq',q[:,where[c]],poly if c<2 else L,optimize=False).reshape(len(j),-1))
        E=np.stack(E,axis=-1)
        if selected is None:
            C.append(terms(j,z,zw,E,*W))
            continue
        for h,jj in enumerate(selected):
            S[h]+=dh*np.einsum('mz,mzc->zc',Fourier(jj-j,z),E,optimize=False)
            at=np.where(np.all(j==jj,axis=1))[0]
            if len(at):Fsaved[h]=E[at[0]]
    if selected is not None:
        return z,zw,nz,len(g),S,Fsaved
    C=np.concatenate(C)
    np.savez(f'intermediate_{tag}_{M}'+('_b2' if derivative else '')+'.npz',ij=ij,coef=C)
    for C0 in cutoffs:
        print(tag,C0,C[np.max(np.abs(ij),axis=1)<=C0].sum(0),flush=True)
if __name__=='__main__':
    if sys.argv[1]=='ref':reference(*map(int,sys.argv[2:]))
    elif sys.argv[1]=='refb2':reference(*map(int,sys.argv[2:]),first_scattered=True)
    elif sys.argv[1]=='feb2':fe(sys.argv[2],list(map(int,sys.argv[3:])),derivative=True)
    else:fe(sys.argv[1],list(map(int,sys.argv[2:])))
