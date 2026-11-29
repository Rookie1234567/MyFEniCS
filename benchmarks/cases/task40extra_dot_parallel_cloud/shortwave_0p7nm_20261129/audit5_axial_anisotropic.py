#!/usr/bin/env python3
"""Independent Gauss integration of all original 3D curl-curl/reaction rows."""
import numpy as np
from numpy.polynomial.legendre import leggauss,Legendre,legvander,legder,legval

def shapes(p,q):
    x,w=leggauss(q)
    nodes=np.r_[-1,Legendre.basis(p).deriv().roots(),1.]
    coeff=np.linalg.solve(legvander(nodes,p),np.eye(p+1))
    return [[legvander(x,p)@coeff,legval(x,legder(coeff,axis=0)).T],
            [legvander(x,p-1),None],w]

_TRANS_PATHS={}
def trans(a,bs):
    # Same NumPy greedy contraction over the same basis and quadrature.
    # Its planning depends only on the expression and operand shapes.
    key=(a.shape,*(b.shape for b in bs))
    path=_TRANS_PATHS.get(key)
    args=('abc,ia,jb,kc->ijk',a,*bs)
    if path is None:
        path=np.einsum_path(*args,optimize='greedy')[0]
        _TRANS_PATHS[key]=path
    return np.einsum(*args,optimize=path)

def audit(U,Ezz,p,xs,ys,half,k0,si,yrange,phase,xe,xh,more=0,phasex=1,k_cov=(0.,0.,0.),px_order=2,py_order=6,nz_cells=2):
    pxs=np.broadcast_to(px_order,(len(xs),))
    starts=np.r_[0,np.cumsum(pxs)]
    nx=int(starts[-1]);ny=py_order*len(ys);nz=nz_cells*p
    Ex=np.einsum('ia,ajk->ijk',xe,U[:xe.shape[1]*ny].reshape(xe.shape[1],ny,nz+1))
    Ey=np.einsum('ia,ajk->ijk',xh,U[xe.shape[1]*ny:].reshape(xh.shape[1],ny,nz+1))
    Ez=np.einsum('ia,ajk->ijk',xh,Ezz.reshape(xh.shape[1],ny,nz))
    F=(Ex,Ey,Ez)
    rr=[np.zeros_like(v) for v in F];dd=[np.zeros_like(v.real) for v in F]
    ys_zs=[shapes(r,r+2+more) for r in (py_order,p)]
    curl=((2,1,1),(1,2,-1),(0,2,1),(2,0,-1),(1,0,1),(0,1,-1))
    def getids(cell,component):
        a,b,c=cell;idx=[]
        for j,c0 in enumerate(cell):
            pp=degrees[j]
            lo=starts[c0] if j==0 else c0*pp
            idx.append(np.arange(lo,lo+pp+(j!=component)))
        ix,iy,iz=idx
        py=np.where(iy==ny,phase,1);px=np.where(ix==nx,phasex,1)
        return np.ix_(ix%nx,iy%ny,iz),px[:,None,None]*py[None,:,None]
    loss=0.
    for a,dx in enumerate(xs):
      degrees=(int(pxs[a]),py_order,p)
      s=[shapes(degrees[0],degrees[0]+2+more),*ys_zs]
      qweight=np.einsum('i,j,k->ijk',*[v[2] for v in s])
      for b,dy in enumerate(ys):
        for c in range(nz_cells):
          dz=half/nz_cells; sizes=(dx,dy,dz); w=qweight*(dx*dy*dz/8)
          cell=(a,b,c); eps=si if a==1 and b in yrange else 1.
          ids=[getids(cell,i) for i in range(3)]
          pol=[F[i][index]*ph for i,(index,ph) in enumerate(ids)]
          def fe(i):
              return [s[j][int(j==i)][0] for j in range(3)]
          def de(i,j):
              mat=fe(i)
              mat[j]=s[j][0][1]*(2/sizes[j])+1j*k_cov[j]*mat[j]
              return mat
          e=[trans(v,fe(i)) for i,v in enumerate(pol)]
          d=[trans(pol[i],de(i,j))*sg for i,j,sg in curl]
          cs=[d[0]+d[1],d[2]+d[3],d[4]+d[5]]
          csabs=[abs(d[0])+abs(d[1]),abs(d[2])+abs(d[3]),abs(d[4])+abs(d[5])]
          loss+=float(eps.imag*sum(np.sum(w*abs(v)**2) for v in e))
          put=lambda f,arr:trans(f,[t.T for t in arr])
          ab=lambda arr:[abs(v) for v in arr]
          for i,(ix,ph) in enumerate(ids):
              mass=-k0*k0*eps
              v=put(e[i]*w*mass,fe(i))
              den=put(abs(e[i])*w*abs(mass),ab(fe(i)))
              for k,(j,t,sg) in enumerate(curl):
                  if i==j:
                    A=de(i,t)
                    v+=sg*put(cs[k//2]*w,[m.conj() for m in A])
                    den+=put(csabs[k//2]*w,ab(A))
              rr[i][ix]+=v*np.conj(ph)
              dd[i][ix]+=den
    tr=lambda a,i:np.concatenate([a[0][:,:,i].ravel(),a[1][:,:,i].ravel()])
    scaled=lambda r,d:float(np.max(abs(r)/np.maximum(1e-300,d)))
    return [tr(rr,0),tr(rr,-1)],[tr(dd,0),tr(dd,-1)],[scaled(r[:,:,1:-1],d[:,:,1:-1]) for r,d in zip(rr[:2],dd[:2])]+[scaled(rr[2],dd[2])],loss
