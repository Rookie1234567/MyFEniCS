"""Axial static condensation of the uniformly spaced background FE sectors.

The fine operator is unchanged. Store one private-block LU and coupling
pair per Fourier sector, plus one pivoted LU for its plane-trace system.
"""
import numpy as np
from scipy import sparse as sp
from scipy.linalg import lu_factor,lu_solve,LinAlgWarning
import warnings
from fft_background_grouped_20261127 import BandFactor

class AxialLayout:
    def __init__(self,p,nz):
        z=p*nz; m=p*p
        t=np.arange(2*m)[:,None]*(z+1)+np.arange(z+1)
        v=2*m*(z+1)+np.arange(m)[:,None]*z+np.arange(z)
        self.plane=t[:,::p].T
        self.inside=np.array([np.r_[t[:,j*p+1:(j+1)*p].ravel(),v[:,j*p:(j+1)*p].ravel()] for j in range(nz)])
        self.t=self.plane.ravel()
        el=np.r_[self.t,self.inside.ravel()]
        if not np.array_equal(np.sort(el),np.arange(len(el))):
            raise ValueError('Invalid private/trace partition')
        self.nz=nz;self.b=2*m
        self.c=self.inside.shape[1]
        self.diag=np.arange(self.b)
        self.pick=np.arange(self.b*(nz+1)).reshape(nz+1,self.b)
        self.i2=np.concatenate((self.pick[:-1],self.pick[1:]),axis=1)
        ij=self.i2
        self.rows=np.broadcast_to(ij[:,:,None],(nz,2*self.b,2*self.b)).ravel()
        self.cols=np.broadcast_to(ij[:,None,:],(nz,2*self.b,2*self.b)).ravel()
        self.id_perm=np.arange(len(self.t))
        # Interleaved private and trace indices enable a sparse invariant check.
        self.audit_order=el
        self.audit_stride=sp.eye(nz,format='csr')
        r=np.tile(np.arange(2*self.b),nz)+np.repeat(np.arange(nz)*self.b,2*self.b)
        self.pull=sp.csr_matrix((np.ones(len(r)),(np.arange(len(r)),r)),shape=(len(r),len(self.t)))

class AxialFactor:
    def __init__(self,mat,L,verify=True,rtol=2e-12):
        self.L=L
        i=L.inside[0]
        tt=L.plane[:2].ravel()
        S=mat[L.t,:][:,L.t]
        B=mat[i,:][:,i].toarray()
        E=mat[i,:][:,tt].toarray()
        F=mat[tt,:][:,i].toarray()
        if verify:
            # Check ALL repeated local blocks and that no other couplings exist.
            spec=(sp.kron(L.audit_stride,sp.csr_matrix(B),format='csr'),
                  sp.kron(L.audit_stride,sp.csr_matrix(E),format='csr')@L.pull,
                  L.pull.T@sp.kron(L.audit_stride,sp.csr_matrix(F),format='csr'))
            pairs=((L.inside.ravel(),L.inside.ravel()),(L.inside.ravel(),L.t),(L.t,L.inside.ravel()))
            for (r,c),e in zip(pairs,spec):
                delta=mat[r,:][:,c]-e
                if delta.nnz and np.max(np.abs(delta.data))>rtol*max(1e-200,np.max(np.abs(e.data),initial=0)):
                    raise ValueError('Non-translational or nonlocal private coupling')
        with warnings.catch_warnings():
            warnings.simplefilter('error',LinAlgWarning)
            self.private=lu_factor(B,check_finite=False)
        self.F=F
        # B^{-1}E permits one recovery matrix product rather than a second solve.
        self.U=lu_solve(self.private,E,check_finite=False)
        D=F@self.U
        R=sp.csr_matrix((np.broadcast_to(D,(L.nz,)+D.shape).ravel(),(L.rows,L.cols)),shape=S.shape)
        S=(S-R).tocsr(); S.eliminate_zeros()
        self.trace=BandFactor(S,L.id_perm)
        # Probe the realized finite-element sector, not only a synthetic control.
        j=np.arange(mat.shape[0])
        v=np.cos(.23*j)+1j*np.sin(.43*j)
        g=mat@v
        chk=self.solve(g)
        self.check=float(np.linalg.norm(chk-v)/np.linalg.norm(v))
        self.backward=float(np.linalg.norm(mat@chk-g)/np.linalg.norm(g))
        if not np.isfinite(self.check+self.backward) or self.check>1e-8 or self.backward>1e-10:
            raise ValueError(f'Sector audit failed: {self.check}, {self.backward}')

    def solve(self,b):
        L=self.L; k=L.b
        y=lu_solve(self.private,b[L.inside].T,check_finite=False).T
        x=b[L.plane].copy()
        corr=y@self.F.T
        x[:-1]-=corr[:,:k]
        x[1:]-=corr[:,k:]
        xt=self.trace.solve(x.ravel())
        xi=y-xt[L.i2]@self.U.T
        ans=np.empty_like(b)
        ans[L.t]=xt;ans[L.inside]=xi
        return ans

    @property
    def nbytes(self):
        private=sum(a.nbytes for a in (*self.private,self.F,self.U))
        return private+(self.trace.nbytes if hasattr(self.trace,'nbytes') else self.trace.lu.nbytes+self.trace.pivot.nbytes)

def memory_bytes(f):
    return f.nbytes if isinstance(f,AxialFactor) else f.lu.nbytes+f.pivot.nbytes

class LocalAxialFactor(AxialFactor):
    """Construct the condensed factors directly from one uniform slab."""
    def __init__(self,mat,L,L1,low,high,chunk_layout=None):
        self.L=L
        t=L1.t; i=L1.inside[0]; b=L.b; n=len(L.t); nz=L.nz
        B=mat[np.ix_(i,i)]
        E=mat[np.ix_(i,t)]
        F=mat[np.ix_(t,i)]
        with warnings.catch_warnings():
            warnings.simplefilter('error',LinAlgWarning)
            self.private=lu_factor(B,check_finite=False)
        self.F=F
        self.U=lu_solve(self.private,E,check_finite=False)
        self.check=float(np.linalg.norm(B@self.U-E)/max(np.linalg.norm(E),1e-200))
        # Guard a weak local factor separately from trace pivoting.
        cond=float(np.linalg.cond(B))
        if not np.isfinite(cond+self.check) or cond>1e8 or self.check>1e-10:
            raise ValueError(f'Local block audit failed; cond={cond}, residual={self.check}')
        S=mat[np.ix_(t,t)]-F@self.U
        self.chunk_fallback=None
        self.backward=cond
        if chunk_layout is not None:
            from chunk_trace_20261127 import ChunkTrace
            try:
                self.trace=ChunkTrace(S,b,chunk_layout,low,high)
                return
            except (ValueError,np.linalg.LinAlgError) as e:
                self.chunk_fallback=str(e)
        if nz==1:
            S[:b,:b]+=low;S[-b:,-b:]+=high
        off=np.arange(b)[:,None]-np.arange(b)[None,:]
        kl=ku=2*b-1
        D=np.zeros((2*kl+ku+1,n),complex,order="F")
        for a in range(2):
          for c in range(2):
            ix=kl+ku+(a-c)*b+off
            rr=(np.arange(nz)+c)*b
            cols=np.arange(b)[None,:]+rr[:,None]
            D[ix[None],cols[:,None,:]]+=S[a*b:(a+1)*b,c*b:(c+1)*b]
        if nz!=1:
            D[kl+ku+off,np.arange(b)]+=low
            D[kl+ku+off,n-b+np.arange(b)]+=high
        f=BandFactor.__new__(BandFactor)
        from scipy.linalg.lapack import zgbtrf
        f.perm=L.id_perm; f.kl=kl; f.ku=ku
        f.lu,f.pivot,info=zgbtrf(D,kl,ku,overwrite_ab=1)
        if info: raise ValueError(f'Local trace factor status {info}')
        self.trace=f
        self.backward=cond
