"""Single-sector H(curl) plane-wave checks with analytic references.

The domain is filled with air. Its bottom cap is a half-space interface;
the phase is referenced to the top plane for the incoming and reflected
fields and to the bottom plane for transmission. Nothing is patterned.
No global 3-D matrix or global volume vectors are allocated.
"""
from dataclasses import dataclass,asdict
from pathlib import Path
import json,numpy as np
from scipy import sparse as sp
import bg07 as b
from fft_background_grouped_20261127 import BandFactor
from physical_bloch_basis_20261127 import forms as aforms, projection
from tensor_volume_20261127 import forms,kron_terms
from collections import defaultdict
from time import monotonic

@dataclass(frozen=True)
class Config:
    nx:int=50
    ny:int=50
    nz:int=85
    px:int=3
    py:int=3
    pz:int=3
    cx:float=1.
    cy:float=1.
    phi:float=90.
    graze:float=1.
    bottom:str='Si'
    height:float=float(b.H)
    name:str=''
    anchor:tuple=(0,0)

def construct(c):
    k,P=b.k,b.P
    lx,ly=k*np.cos(np.deg2rad(c.graze))*np.array([np.cos(np.deg2rad(c.phi)),np.sin(np.deg2rad(c.phi))])
    am,an=c.anchor
    Kx,Ky=lx+am*2*np.pi/P,ly+an*2*np.pi/P
    ms,ns=np.arange(-32,33),np.arange(-60,61)
    orders=[(int(m),int(n)) for m in ms for n in ns]
    groups=defaultdict(list)
    for m,n in orders: groups[m%c.nx,n%c.ny].append((m,n))
    def xy(p,N,t,carrier,v):
        h=P/N
        return tuple(a.toarray() for a in aforms(p,N,h,t,carrier)),projection(p,N,h,t,v*2*np.pi/P,32,carrier)
    X,(hx,ex)=xy(c.px,c.nx,Kx,c.cx,ms-am);Y,(hy,ey)=xy(c.py,c.ny,Ky,c.cy,ns-an)
    az=tuple(sp.csr_matrix(v) for v in b.mats(c.pz,[c.height/c.nz]*c.nz))
    z=c.pz*c.nz;d=c.px*c.py
    shapes=[(c.px,c.py,z+1)]*2+[(c.px,c.py,z)]
    edge=np.arange(2*d)*(z+1)
    size=d*(3*z+2)
    below=b.si if c.bottom=='Si' else 1.
    def proj(mn):
        m,n=mn; j=m+32; l=n+60
        F=np.zeros((2,2*d),complex)
        F[0,:d]=np.kron(ex[j,:c.px],hy[l,:c.py])
        F[1,d:]=np.kron(hx[j,:c.px],ey[l,:c.py])
        return F
    def modal(mn,e):
        m,n=mn
        qxy=np.array([lx,ly])/k+np.array([m,n])*.7/P
        l=np.linalg.norm(qxy)
        v=qxy/l if l>1e-13 else np.array([1.,0.])
        s=np.array([-v[1],v[0]])
        q=np.sqrt(e-l*l+0j)
        return q, np.column_stack((s,v)),q*np.eye(2)+np.outer(qxy,qxy)/q
    def reduce(A,p,N,j):
        v=np.exp(2j*np.pi*j*np.arange(N)/N)
        return tuple(sp.csr_matrix(np.einsum('ijk,j->ik',a[:p].reshape(p,N,p),v)) for a in A)
    order_z=np.argsort(np.r_[np.tile(np.arange(z+1),2*d),np.tile(np.arange(z)+.5,d)],kind="stable")
    def solve(order, volume_rhs=None, primary_incident=None):
      ix,iy=order[0]%c.nx,order[1]%c.ny
      members=groups[ix,iy]
      scale=-1j*k*P*P*c.nx*c.ny
      curl,mass=forms(reduce(X,c.px,c.nx,(ix-am)%c.nx),reduce(Y,c.py,c.ny,(iy-an)%c.ny),az)
      A=kron_terms(curl+[(i,j,-k*k,*axes) for i,j,_,*axes in mass],shapes)
      for hi,e in enumerate((below,1.)):
        B=np.zeros((2*d,2*d),complex)
        for mn in members:
          F=proj(mn);_,_,Ym=modal(mn,e)
          B+=F.conj().T@Ym@F
        es=edge+hi*z
        A=A+sp.csr_matrix((scale*B.ravel(),(np.repeat(es,len(es)),np.tile(es,len(es)))),shape=A.shape)
      A.eliminate_zeros(); LU=BandFactor(A,order_z)
      q,Q,Ya=modal(order,1.); qs,_,Ys=modal(order,below)
      if q.real <= 0.:
        raise ValueError(f'Incident order {order} is not propagating')
      inc=Q
      if volume_rhs is not None:
        if volume_rhs.shape != (size,):
            raise ValueError((volume_rhs.shape, size))
        rhs=volume_rhs.copy()
        if primary_incident is not None:
          if ix or iy:
            raise ValueError("The primary incoming port is in a different cell Fourier sector")
          _,_,Y0=modal((0,0),1.)
          rhs[edge+z]+=2*scale*proj((0,0)).conj().T@Y0@primary_incident
        v=LU.solve(rhs)
        err=np.linalg.norm(A@v-rhs)/np.linalg.norm(rhs)
        F=proj(order)
        return (Q.T@(F@v[edge+z]),Q.T@(F@v[edge]),float(err))
      rhs=np.zeros((size,2),complex)
      rhs[edge+z,:]=2*scale*proj(order).conj().T@Ya@inc
      u=np.column_stack([LU.solve(rhs[:,j]) for j in range(rhs.shape[1])])
      r=np.diag(Q.T@np.linalg.solve(Ya+Ys,(Ya-Ys)@Q))
      t=1+r
      rf=r*np.exp(2j*k*q*c.height)
      tf=t*np.exp(1j*k*q*c.height)
      ref=(np.diag(rf),np.diag(tf))
      R={};T={};off=[]
      for mn in members:
        qa,Qa,YYa=modal(mn,1.);qb,Qb,YYb=modal(mn,below)
        F=proj(mn)
        ra=Qa.T@(F@u[edge+z,:]-(inc if mn==order else 0))
        ta=Qb.T@(F@u[edge,:])
        if mn==order:R=ra;T=ta
        else:
          polpower=lambda V,W:np.diag((V.conj().T@W@V).real)/np.diag((Q.T@Ya@Q).real)
          off.append(dict(order=mn,Emax=float(max(np.max(abs(ra)),np.max(abs(ta)))),
                  R=polpower(ra,Qa.T@YYa@Qa).tolist(),T=polpower(ta,Qb.T@YYb@Qb).tolist()))
      enc=lambda x:np.stack((x.real,x.imag),axis=-1).tolist()
      fl=lambda x,Y:np.diag((x.conj().T@Q.T@Y@Q@x).real)/np.diag((Q.T@Ya@Q).real)
      out={key:enc(j) for key,j in [('reflection',R),('transmission',T),('reflection_ref',ref[0]),('transmission_ref',ref[1]),('interface_r',r)]}
      out.update(bandwidth=[LU.kl,LU.ku],q=float(q.real),qs=enc(qs),ndof=size,reflection_abs_error=np.abs(np.diag(R)-rf).tolist(),transmission_abs_error=np.abs(np.diag(T)-tf).tolist(),
        reflection_power=fl(R,Ya).tolist(),reflection_power_ref=fl(ref[0],Ya).tolist(),
        transmission_power=fl(T,Ys).tolist(),transmission_power_ref=fl(ref[1],Ys).tolist(),
        cross_pol_E=float(max(abs(R[0,1]),abs(R[1,0]),abs(T[0,1]),abs(T[1,0]))),
        off_order=off,residual=(np.linalg.norm(A@u-rhs,axis=0)/np.linalg.norm(rhs,axis=0)).tolist())
      assert max(out['residual'])<1e-7
      return out
    def plane_source(mn,tangential):
      # Unit physical plane-wave lateral envelope in this port, constant in z.
      from physical_bloch_basis_20261127 import basis_quadrature
      _,w,phi,_,_=basis_quadrature(c.pz,c.pz+2)
      zz=np.zeros(z+1)
      for i in range(c.nz):
        zz[i*c.pz:i*c.pz+c.pz+1]+=(w@phi)*(c.height/(2*c.nz))
      lat=proj(mn).conj().T@tangential
      rhs=np.zeros(size,complex)
      rhs[:2*d*(z+1)]=(lat[:,None]*zz).ravel()*(k*k*(b.si-1)*P*P*c.nx*c.ny)
      return rhs
    solve.plane_source=plane_source
    return solve

def main():
  cfg=[
     Config(name='p3_old'),Config(cx=.98,cy=.98,name='p3_mild'),
     Config(cx=.8,cy=.8,name='p3_rejected'),Config(ny=51,name='p3_y51'),Config(ny=52,name='p3_y52'),
     Config(bottom='air',name='p3_old_air'),Config(cx=.98,cy=.98,bottom='air',name='p3_mild_air'),
     Config(py=4,name='py4_old'),Config(py=5,name='py5_old'),Config(py=5,pz=5,name='py5_pz5_old'),
     Config(py=5,pz=5,cy=.98,name='py5_pz5_mild'),
     Config(phi=85,name='p3_old_85'),Config(phi=85,cx=.98,cy=.98,name='p3_mild_85'),
     Config(phi=85,py=5,pz=5,name='py5_pz5_old_85')]
  out={}
  for c in cfg:
    t=monotonic();f=construct(c)
    out[c.name]={'mesh':asdict(c),'cases':{}}
    for mn in [(0,0),(-1,-46),(0,-50),(-10,-2)]:
      out[c.name]['cases'][str(mn)]=f(mn)
    print(c.name,round(monotonic()-t,3),[(mn,[f'{v:.2g}' for v in d['reflection_abs_error']],[f'{v:.2g}' for v in d['transmission_abs_error']],f"{max((max(z['R']+z['T']) for z in d['off_order']),default=0.):.2g}") for mn,d in out[c.name]['cases'].items()],flush=True)
    (b.D/'flat_transfer07_banded.json').write_text(json.dumps(out,indent=2))
if __name__=='__main__':main()
