"""Second exact condensation of the constant-coefficient background trace blocks."""
import numpy as np
from scipy import sparse as sp
from scipy.linalg import lu_factor,lu_solve
from fft_background_grouped_20261127 import BandFactor

class ChunkLayout:
    def __init__(self,nz,b,q):
        boundaries=np.r_[np.arange(0,nz,q),nz]
        self.n=n=b*(nz+1)
        self.keep=(b*boundaries[:,None]+np.arange(b)).ravel()
        t=np.arange(len(self.keep)).reshape(-1,b)
        self.groups={}
        for m in np.unique(np.diff(boundaries)):
            ids=np.flatnonzero(np.diff(boundaries)==m)
            inner=(b*boundaries[ids,None]+np.arange(b,b*m)[None,:])
            ends=np.concatenate((t[ids],t[ids+1]),axis=1)
            self.groups[int(m)]=(inner,ends,ids)
        self.perm=np.arange(len(self.keep))

class ChunkTrace:
    def __init__(self,S,b,layout,low,high):
        self.L=L=layout
        self.factors={}
        C=np.zeros((len(L.keep),len(L.keep)),complex)
        self.maxcond=0.
        for m,(ix,ends,groups) in L.groups.items():
            W=np.zeros(((m+1)*b,(m+1)*b),complex)
            for j in range(m):
                I=slice(j*b,(j+2)*b)
                W[I,I]+=S
            p=np.r_[np.arange(b),m*b+np.arange(b)]
            u=np.arange(b,m*b)
            H=W[np.ix_(p,p)]
            if m>1:
                D=W[np.ix_(u,u)]
                cond=float(np.linalg.cond(D))
                if not np.isfinite(cond) or cond>1e8:
                    raise ValueError(f'Chunk private inverse failed condition guard: {cond}')
                self.maxcond=max(self.maxcond,cond)
                F=W[np.ix_(p,u)]
                E=W[np.ix_(u,p)]
                fac=lu_factor(D,check_finite=False)
                U=lu_solve(fac,E,check_finite=False)
                if np.linalg.norm(D@U-E)>1e-9*max(1e-100,np.linalg.norm(E)):
                    raise ValueError('Chunk private inverse failed original residual guard')
                H-=F@U
                self.factors[m]=(fac,F,U)
            # Each advanced index set updates disjoint blocks within one chunk.
            # Neighboring chunks share one trace plane so accumulate their contributions.
            np.add.at(C,(ends[:,:,None],ends[:,None,:]),H)
        C[:b,:b]+=low;C[-b:,-b:]+=high
        self.outer=BandFactor(sp.csr_matrix(C),L.perm)

    def solve(self,f):
        L=self.L; rhs=f[L.keep].copy()
        local={}
        for m,(i,t,_) in L.groups.items():
            if m==1: continue
            fac,F,U=self.factors[m]
            g=lu_solve(fac,f[i].T,check_finite=False).T
            local[m]=g
            np.add.at(rhs,t,g@(-F.T))
        trace=self.outer.solve(rhs)
        e=np.empty_like(f);e[L.keep]=trace
        for m,(i,t,_) in L.groups.items():
            if m==1: continue
            e[i]=local[m]-trace[t]@self.factors[m][2].T
        return e

    @property
    def nbytes(self):
        return self.outer.lu.nbytes+self.outer.pivot.nbytes+sum(sum(x.nbytes for x in (*fac,F,U)) for fac,F,U in self.factors.values())
