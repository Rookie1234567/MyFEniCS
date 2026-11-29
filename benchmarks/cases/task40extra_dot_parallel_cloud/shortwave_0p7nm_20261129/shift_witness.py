#!/usr/bin/env python3
"""Reconstructed physical lower slab, fresh tensor Nedelec basis; not historical coefficients."""
import json,time,resource
import numpy as np
from scipy import linalg as la
from numpy.polynomial.legendre import leggauss,legvander,Legendre
from scipy.interpolate import BarycentricInterpolator
from parity import check,PER,K0,SI,HALF
from threadpoolctl import threadpool_info

def mats(p, widths, phase=None, selected=None):
    g,w=leggauss(p+2)
    nodes=np.r_[-1.,Legendre.basis(p).deriv().roots(),1.]
    h=BarycentricInterpolator(nodes,np.eye(p+1),axis=0,rng=0)
    hf,hd=h(g),h.derivative(g)
    ef=legvander(g,p-1)
    nn=len(widths)*p
    fixed=phase is None
    M=np.zeros((nn+1,nn+1),complex);K=M.copy()
    D=np.zeros((nn,nn+1),complex);L=np.zeros((nn,nn),complex)
    for j,a in enumerate(widths):
        if selected is not None and j not in selected:continue
        v=np.arange(j*p,j*p+p+1); u=v[:-1]
        M[np.ix_(v,v)]+=hf.T @ (w[:,None]*hf)*a/2
        K[np.ix_(v,v)]+=hd.T @ (w[:,None]*hd)*2/a
        L[np.ix_(u,u)]+=ef.T @ (w[:,None]*ef)*a/2
        D[np.ix_(u,v)]+=ef.T @ (w[:,None]*hd)
    if not fixed:
        M[:,0]+=M[:,-1]*phase; M[0,:]+=M[-1,:]*phase.conjugate()
        K[:,0]+=K[:,-1]*phase; K[0,:]+=K[-1,:]*phase.conjugate()
        D[:,0]+=D[:,-1]*phase
        return M[:-1,:-1],K[:-1,:-1],L,D[:,:-1]
    return M.real,K.real,L.real,D.real

def blocks(widths,yrange,lam):
    xx=[(PER-6.296296296296296)/2,6.296296296296296,(PER-6.296296296296296)/2]
    theta=np.deg2rad(88);phx=np.exp(1j*K0*PER*np.sin(theta)*np.cos(np.pi/2));phy=np.exp(1j*K0*PER*np.sin(theta))
    Mx,Kx,Lx,Dx=mats(2,xx,phase=phx); Mxa,_,Lxa,_=mats(2,xx,phase=phx,selected=[1])
    My,Ky,Ly,Dy=mats(3,widths,phase=phy); Mya,_,Lya,_=mats(3,widths,phase=phy,selected=yrange)
    kr=np.kron; h=lambda j:j.conj().T
    M1=kr(Lx,My); M2=kr(Mx,Ly); mass=la.block_diag(M1,M2)
    Cxy=-kr(Dx,h(Dy)); Ct1=kr(Lx,Ky); Ct2=kr(Kx,Ly)
    Kt=np.block([[Ct1-K0**2*(M1+(SI-1)*kr(Lxa,Mya)), Cxy],
                [h(Cxy),Ct2-K0**2*(M2+(SI-1)*kr(Mxa,Lya))]])
    G=np.vstack((kr(Dx,My),kr(Mx,Dy)))
    Kn=kr(Kx,My)+kr(Mx,Ky)-K0**2*(kr(Mx,My)+(SI-1)*kr(Mxa,Mya))
    return Kt,mass,G,Kn

def run():
    check('live_preflight')
    assert len(threadpool_info())>0 and all(t['num_threads']==1 for t in threadpool_info())
    assert np.finfo(np.longdouble).nmant>np.finfo(float).nmant
    M,K,_,_=mats(7,[HALF/4]*4)
    vals,vs=la.eigh(K[1:-1,1:-1],M[1:-1,1:-1],check_finite=True)
    # A general axial panel combines the stiffness and mass couplings to both endpoints.
    # Use actual endpoint columns plus deterministic dense/weak forcing controls.
    rng=np.random.default_rng(314159)
    widths=[(5.555555555555556)/10]*10 + [(7.407407407407407)/14]*14+[(5.555555555555556)/10]*10
    lam=float(vals[11]); Kt,Mt,G,N=blocks(widths,range(10,24),lam)
    T=Kt+lam*Mt; C=-np.sqrt(lam)*G; D=C.conj().T
    A=np.block([[T,C],[D,N]])
    Nt=la.lu_factor(N,check_finite=False)
    U=la.lu_solve(Nt,D,check_finite=False)
    S=la.lu_factor(T-C@U,check_finite=False)
    split=N.shape[0]*2
    def inv(rhs):
        u=la.lu_solve(Nt,rhs[split:],check_finite=False)
        t=la.lu_solve(S,rhs[:split]-C@u,check_finite=False)
        n=la.lu_solve(Nt,rhs[split:]-D@t,check_finite=False)
        return np.concatenate((t,n),axis=0)
    m_edge=vs[:,11]@M[1:-1,[0,-1]]
    k_edge=vs[:,11]@K[1:-1,[0,-1]]
    E=rng.normal(size=(split,8))+1j*rng.normal(size=(split,8))
    B=np.vstack([Kt@E*m_edge[np.arange(8)%2]+Mt@E*k_edge[np.arange(8)%2],
                 (D@E)*(k_edge[np.arange(8)%2]/lam)])
    B=np.column_stack([B, rng.normal(size=(A.shape[0],3))+1j*rng.normal(size=(A.shape[0],3)), np.eye(A.shape[0])[:,[0,53,600,1223,1224,1600,1835]]])
    check('factors')
    Awide=A.astype(np.clongdouble)
    Bw=B.astype(np.clongdouble); Aabs=abs(A)
    def raw_res(x,wide):
        return (Bw-Awide@x.astype(np.clongdouble)).astype(complex) if wide else B-A@x
    def metrics(x):
        r=abs(raw_res(x,True)); norm=Aabs@abs(x)+abs(B)
        err=np.divide(r,norm,out=np.zeros_like(r),where=norm!=0)
        j,c=np.unravel_index(err.argmax(),err.shape)
        return dict(worst=err[j,c],row=int(j),col=int(c),num=r[j,c],den=norm[j,c],per_rhs=err.max(axis=0).tolist())
    x=inv(B)
    x64=x+inv(raw_res(x,False)); xw=x+inv(raw_res(x,True))
    direct=la.solve(A,B,assume_a='gen',check_finite=False)
    check('end')
    print(json.dumps(dict(shift_index=11,lam_nm_inv2=lam,N=N.shape[0],S=split,
          precision_mantissa=int(np.finfo(np.longdouble).nmant),
          head=[metrics(u) for u in [x,x64,xw,direct]],
          max_relative_to_direct=[float(np.linalg.norm(u-direct)/np.linalg.norm(direct)) for u in [x,x64,xw]],peak_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss),allow_nan=False))
if __name__=='__main__': run()
