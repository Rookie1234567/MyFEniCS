"""Structured H(curl) volume actions for an affine taper, without global sparse assembly."""
import numpy as np
from scipy import sparse as sp
from scipy.fft import fft2,ifft2
from scipy.interpolate import BarycentricInterpolator
from numpy.polynomial.legendre import leggauss,legvander,Legendre
from fft_background_grouped_20261127 import BandFactor,snap,trim

def forms(A,B,C):
    X,S,L,D=A; Y,T,M,E=B; Z,U,N,F=C
    return [
       (0,0,1,L,T,Z),(0,0,1,L,Y,U),(1,1,1,S,M,Z),(1,1,1,X,M,U),
       (2,2,1,S,Y,N),(2,2,1,X,T,N),
       (0,1,-1,D,E.getH(),Z),(1,0,-1,D.getH(),E,Z),
       (0,2,-1,D,Y,F.T),(2,0,-1,D.getH(),Y,F.conj()),
       (1,2,-1,X,E,F.T),(2,1,-1,X,E.getH(),F.conj())],[
       (0,0,1,L,Y,Z),(1,1,1,X,M,Z),(2,2,1,X,Y,N)]

def kron_terms(terms,shapes):
    b=[[None]*3 for _ in range(3)]
    for i,j,s,*ks in terms:
        Q=s*sp.kron(sp.kron(ks[0],ks[1],format='csr'),ks[2],format='csr')
        b[i][j]=Q if b[i][j] is None else b[i][j]+Q
    return sp.bmat(b,format='csr')

class Tensor:
    def __init__(self,axes,shapes):
        self.axes=tuple(tuple(sp.csr_matrix(a) for a in ax) for ax in axes)
        self.shapes=shapes;self.sizes=np.array([np.prod(s) for s in shapes])
        self.curl,self.mass=forms(*self.axes)
    def views(self,x):
        return [z.reshape(sh) for z,sh in zip(np.split(x,np.cumsum(self.sizes)[:-1]),self.shapes)]
    def apply(self,x,k2=0,part=None):
        source=self.views(x); y=np.zeros_like(x); dest=self.views(y)
        for terms,weight in ((self.curl,1 if part!='mass' else 0),(self.mass,1 if part=='mass' else -k2)):
            if not weight:continue
            for i,j,s,*ks in terms:
                u=source[j]
                for aa in (2,1,0):
                    v=np.moveaxis(u,aa,0)
                    h=ks[aa]@v.reshape(v.shape[0],-1)
                    u=np.moveaxis(h.reshape((h.shape[0],)+v.shape[1:]),0,aa)
                dest[i][:]+=weight*s*u
        return y

def cut_plan(p,nx,ny,nz,P,H,mode,ql,qz,offset_y_nm=0.):
    n=np.array([nx,ny,nz]); h=np.array([P/nx,P/ny,H/nz]); shape=n*p
    splits=[p for p in h[2]*np.arange(nz+1)]
    nodes=np.r_[-1.,Legendre.basis(p).deriv().roots(),1.]
    basis=BarycentricInterpolator(nodes,np.eye(p+1),axis=0,rng=0)
    l,lw=leggauss(ql);z,zw=leggauss(qz)
    def bounds(v):
        t=np.asarray(v)/H
        if mode=='flat':
            q=np.broadcast_to([P/2-2.,P/2+2.,P/2-2.,P/2+2.],t.shape+(4,))
        else:
            q=P/2+np.array([-2.35,2.3,-2.05,1.8])+t[...,None]*np.array([.7,-.4,-.12,.64])
        return (q+np.array([0.,0.,offset_y_nm,offset_y_nm])).reshape(t.shape+(2,2))
    lo,hi=bounds(0),bounds(H)
    if min(lo[1,0],hi[1,0])<=0 or max(lo[1,1],hi[1,1])>=P:
        raise ValueError("This cut-plan translation must stay inside the periodic cell")
    for d in range(2):
      for k in range(1,n[d]):
        edge=k*h[d]
        for r,s in zip(lo[d],hi[d]):
          if (r-edge)*(s-edge)<0:splits.append(H*(edge-r)/(s-r))
    splits=np.unique(splits)
    data=[[] for _ in range(3)];vtotal=0.
    for u,v in zip(splits,splits[1:]):
      iz=min(int(((u+v)/2)/h[2]),nz-1);zs=(u+v)/2+(v-u)*z/2
      b=bounds(zs)
      xlo,ylo=np.maximum(np.floor(b[:,:,0].min(axis=0)/h[:2]).astype(int),0)
      xhi,yhi=np.minimum(np.floor(b[:,:,1].max(axis=0)/h[:2]).astype(int),n[:2]-1)
      for ix in range(xlo,xhi+1):
       for iy in range(ylo,yhi+1):
        cell=np.array([ix,iy,iz]); origin=cell*h
        a=np.maximum(b[:,:,0],origin[:2]);c=np.minimum(b[:,:,1],origin[:2]+h[:2])
        if np.min(c-a)<=0:continue
        lateral=(a+c)[:,:,None]/2+(c-a)[:,:,None]*l[None,None,:]/2
        refxy=2*(lateral-origin[:2][None,:,None])/h[:2][None,:,None]-1
        refz=2*(zs-origin[2])/h[2]-1
        vtotal+=np.dot(zw,(c-a).prod(axis=1))*(v-u)/2
        vectors=[]
        for d,t in enumerate((refxy[:,0],refxy[:,1])):
            vectors.append([legvander(t,p-1),basis(t)])
        for comp in range(3):
            g=[]
            for d in range(2):
                b1=vectors[d][d!=comp]
                g.append(np.einsum('qia,i,qib,q->qab',b1,lw,b1,(c-a)[:,d]/2))
            zz=legvander(refz,p-1) if comp==2 else basis(refz)
            j=[cell[k]*p+np.arange(p+(k!=comp)) for k in range(3)]
            j[0]%=shape[0];j[1]%=shape[1]
            ns=(shape[0],shape[1],shape[2]+(comp<2))
            ids=np.ravel_multi_index(np.ix_(*j),ns)
            data[comp].append((ids,g[0],g[1],zz,zw*(v-u)/2))
    packs=[]
    for comp in range(3):
        packs.append(tuple(map(np.stack,zip(*data[comp]))))
    # axial weights were deliberately kept apart from the x/y mass factors
    return packs,vtotal

class Cut:
    def __init__(self,packs,tensor,phase=None):
        self.packs=packs;self.tensor=tensor;self.phase=phase
        self.bytes=sum(a.nbytes for pack in packs for a in pack)
    def __call__(self,x):
        u=np.split(x,np.cumsum(self.tensor.sizes)[:-1]); y=np.zeros_like(x)
        out=np.split(y,np.cumsum(self.tensor.sizes)[:-1])
        for c,(ids,gx,gy,z,w) in enumerate(self.packs):
          for j in range(0,len(ids),192):
            ii=slice(j,j+192); keys=ids[ii]
            e=u[c][keys]
            if self.phase is not None: e*=self.phase[c][None,:,:,None]
            a=np.einsum('kxyz,kqz->kqxy',e,z[ii])
            b=gx[ii]@a@gy[ii].transpose(0,1,3,2)
            v=np.einsum('kqxy,kqz,kq->kxyz',b,z[ii],w[ii],optimize=True)
            if self.phase is not None: v*=self.phase[c].conj()[None,:,:,None]
            np.add.at(out[c],keys.ravel(),v.ravel())
        return y

def fft_inverse(tensor,ports,nx,ny,nz,p,k2,pc="band",diagnostics=None,localz=None,orders=None):
    z=nz*p
    nxy=nx*ny*p*p
    N=sum(tensor.sizes)
    small_shapes=[(p,p,z+1),(p,p,z+1),(p,p,z)]
    plus=np.argsort(np.r_[np.tile(np.arange(z+1),2*p*p),np.tile(np.arange(z)+.5,p*p)],kind='stable')
    edge=np.r_[np.arange(p*p)*(z+1),p*p*(z+1)+np.arange(p*p)*(z+1)]
    d=3*p*p*z+2*p*p
    def reduce(ax,n):
        ph=np.exp(2j*np.pi*np.outer(np.arange(n),np.arange(n))/n)
        return [tuple(sp.csr_matrix(np.einsum('ijk,j->ik',A[:p].toarray().reshape(p,n,p),v)) for A in ax) for v in ph]
    xa=reduce(tensor.axes[0],nx); ya=reduce(tensor.axes[1],ny)
    from axial_pc_20261127 import AxialLayout,AxialFactor,LocalAxialFactor,memory_bytes
    if pc in {"axial","axial_local","axial_chunk"}: layout=AxialLayout(p,nz)
    chunk_layout=None
    if pc=="axial_chunk":
        from chunk_trace_20261127 import ChunkLayout
        chunk_layout=ChunkLayout(nz,2*p*p,6)
    if pc in {"axial_local","axial_chunk"}:
        l1=AxialLayout(p,1)
        localsh=[(p,p,p+1),(p,p,p+1),(p,p,p)]
        localz=tuple(sp.csr_matrix(v) for v in localz)
        dim=np.cumsum([0]+[int(np.prod(k)) for k in localsh])
        def local_matrix(X,Y):
            curl,mass=forms(X,Y,localz)
            E=np.zeros((dim[-1],dim[-1]),complex)
            for a,b,s,M1,M2,M3 in curl+[(a,b,-k2,*c) for a,b,_,*c in mass]:
                E[dim[a]:dim[a+1],dim[b]:dim[b+1]] += s*np.kron(np.kron(M1.toarray(),M2.toarray()),M3.toarray())
            return E
    edge_cases={}
    if orders is not None:
        mm,nn=orders
        m,n=np.meshgrid(np.arange(-mm,mm+1),np.arange(-nn,nn+1),indexing='ij')
        m=m.ravel();n=n.ravel()
        for name,port in zip(("substrate","air"),ports):
            beta=port[4]
            for label,idx in (("cutoff",np.argmin(abs(beta))),("evanescent",np.argmax(beta.imag))):
                i,j=int(m[idx]%nx),int(n[idx]%ny)
                edge_cases[name+'_'+label]=[i,j,int(m[idx]),int(n[idx]),float(abs(beta[idx]))]
    extrema={tuple(v[:2]) for v in edge_cases.values()}
    fallback=[]; chunk_fallback=[]; dists=[]; sector_forwards=[]; sector_backwards=[]
    factors=[]
    def operator(X,Y,i,j):
        curl,mass=forms(X,Y,tensor.axes[2])
        mat=kron_terms(curl+[(a,b,-k2,*c) for a,b,_,*c in mass],small_shapes)
        for h,port in enumerate(ports):
            ids=edge+h*z; B=port[7][i,j]
            mat=mat+sp.csr_matrix((B.ravel(),(np.repeat(ids,len(ids)),np.tile(ids,len(ids)))),shape=(d,d))
        mat.eliminate_zeros()
        return mat
    for i,X in enumerate(xa):
      for j,Y in enumerate(ya):
        audited=(i,j) in extrema or (i in {0,1,nx//2,nx-1} and j in {0,1,ny//2,ny-1}) or (i==j and i%4==0)
        mat=None
        if pc not in {"axial_local","axial_chunk"} or audited:
            mat=operator(X,Y,i,j)
        if pc in {"axial","axial_local","axial_chunk"}:
            try:
                if pc=="axial":
                    f=AxialFactor(mat,layout)
                else:
                    E=local_matrix(X,Y)
                    f=LocalAxialFactor(E,layout,l1,ports[0][7][i,j],ports[1][7][i,j],chunk_layout)
                    if f.chunk_fallback: chunk_fallback.append([i,j,f.chunk_fallback])
            except (ValueError,RuntimeError,np.linalg.LinAlgError,Warning) as e:
                fallback.append([i,j,str(e)])
                f=BandFactor(operator(X,Y,i,j) if mat is None else mat,plus)
            else:
                sector_forwards.append(f.check)
                sector_backwards.append(f.backward)
                if audited:
                    g=np.cos(np.arange(d)*.615)+1j*np.sin(np.arange(d)*.393)
                    bench=BandFactor(mat,plus).solve(g)
                    actual=f.solve(g)
                    rel=np.linalg.norm(actual-bench)/np.linalg.norm(bench)
                    residual=np.linalg.norm(mat@actual-g)/np.linalg.norm(g)
                    dists.append([i,j,float(rel),float(residual)])
                    if not np.isfinite(rel+residual) or rel>1e-8 or residual>1e-8:
                        raise ValueError(f'Sector {(i,j)} compact preconditioner comparison failed {rel} {residual}')
        else:
            f=BandFactor(mat,plus)
        factors.append(f)
    l=(z+1,z+1,z)
    sect_cuts=np.cumsum([0]+[p*p*s for s in l])
    def arr(x):
        out=np.empty((nx,ny,d),dtype=x.dtype)
        for j,(v,sz) in enumerate(zip(tensor.views(x),l)):
            dst=out[:,:,sect_cuts[j]:sect_cuts[j+1]].reshape(nx,ny,p,p,sz)
            dst[...]=v.reshape(nx,p,ny,p,sz).transpose(0,2,1,3,4)
        return out
    def unpack(x):
        out=np.empty(N,dtype=x.dtype)
        for j,(v,sz) in enumerate(zip(tensor.views(out),l)):
            src=x[:,:,sect_cuts[j]:sect_cuts[j+1]].reshape(nx,ny,p,p,sz)
            v.reshape(nx,p,ny,p,sz)[...]=src.transpose(0,2,1,3,4)
        return out
    def solve(x):
        q=fft2(arr(x),axes=(0,1),overwrite_x=True)
        for j,f in enumerate(factors):
            ix,iy=divmod(j,ny);q[ix,iy]=f.solve(q[ix,iy])
        return unpack(ifft2(q,axes=(0,1),overwrite_x=True))
    rng=np.random.default_rng(874)
    v=rng.normal(size=N)+1j*rng.normal(size=N)
    rhs=tensor.apply(v,k2)
    idx=np.arange(2*nxy)*(z+1)
    for j,port in enumerate(ports):
        ii=idx+j*z;rhs[ii]+=port[0](v[ii])
    err=np.linalg.norm(solve(rhs)-v)/np.linalg.norm(v)
    assert err<1e-8,err
    if diagnostics is not None:
        diagnostics.update(pc=pc,fallback=fallback,band_comparisons=dists,modal_extreme_sectors=edge_cases,chunk_fallback=chunk_fallback)
        if pc in {"axial_local","axial_chunk"}:
            diagnostics.update(pc_local_max_eq_residual=max(sector_forwards,default=None),pc_local_max_condition=max(sector_backwards,default=None))
        else:
            diagnostics.update(pc_sector_max_error=max(sector_forwards,default=None),pc_sector_max_backward=max(sector_backwards,default=None))
    return solve,sum(map(memory_bytes,factors)),float(err)
