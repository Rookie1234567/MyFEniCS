"""Cell-Fourier inverse of the laterally averaged FE operator, only as a PC."""
import numpy as np
from pathlib import Path
import os, ctypes

def snap(label):
    if os.getenv("MEMPROFILE"):
        lines=Path("/proc/self/status").read_text().splitlines()
        print("MEM",label,[v for v in lines if v.startswith(("VmRSS:","VmSize:","VmHWM:"))],flush=True)

def trim():
    ctypes.CDLL(None).malloc_trim(0)
from scipy import sparse as sp
from scipy.sparse.linalg import splu
from scipy.fft import fft2, ifft2
from scipy.linalg.lapack import zgbtrf,zgbtrs

class BandFactor:
    def __init__(self,block,perm):
        self.perm=perm
        mat=block[perm,:][:,perm].tocoo();d=mat.row-mat.col
        self.kl=int(max(0,d.max()));self.ku=int(max(0,-d.min()))
        arr=np.zeros((2*self.kl+self.ku+1,block.shape[1]),dtype=complex,order="F")
        arr[self.kl+self.ku+d,mat.col]=mat.data
        self.lu,self.pivot,info=zgbtrf(arr,self.kl,self.ku,overwrite_ab=1)
        if info: raise ValueError(f"zgbtrf status {info}")
        self.nnz=self.lu.size

    def solve(self,x):
        w,info=zgbtrs(self.lu,self.kl,self.ku,x[self.perm,None],self.pivot,overwrite_b=1)
        if info: raise ValueError(f"zgbtrs status {info}")
        y=np.empty_like(x);y[self.perm]=w[:,0];return y

def make_inverse(air, mass, coeff, ports, edges, nx, ny, p, nz, scale, reorder=None, band=False):
    z=nz*p
    nxy=nx*ny*p*p
    def grouped(nz, offset):
        ids=np.arange(nxy*nz).reshape(nx,p,ny,p,nz)+offset
        return ids.transpose(0,2,1,3,4).reshape(nx,ny,-1)
    ids=np.concatenate([grouped(z+1,0),grouped(z+1,nxy*(z+1)),
                        grouped(z,2*nxy*(z+1))],axis=-1)
    tid=grouped(1,0)
    t0=np.r_[np.arange(p*p)*(z+1),p*p*(z+1)+np.arange(p*p)*(z+1)]
    ir=ids[0,0]
    N=air.shape[0]
    q=(air[ir,:]-coeff*mass[ir,:]).tocoo()
    inv=np.empty(N,int);inv[ids.ravel()]=np.arange(N)
    a,b,c=np.unravel_index(inv[q.col],ids.shape)
    zkey=np.r_[np.tile(np.arange(z+1),2*p*p),np.tile(np.arange(z)+.5,p*p)]
    axial_order=np.argsort(zkey,kind="stable")
    factors=[]
    trim();snap("bg:start")
    sz=nx*ny
    for kx in range(nx):
      for ky in range(ny):
        if (kx*ny+ky)%8==0: trim();snap(f"bg:block:{kx}:{ky}")
        ph=np.exp(2j*np.pi*(kx*np.arange(nx)[:,None]/nx+ky*np.arange(ny)[None,:]/ny))
        block=sp.csc_matrix((q.data*ph[a,b],(q.row,c)), shape=(len(ir),len(ir)))
        for j,port in enumerate(ports):
            if len(port)>7 and port[7] is not None:
                B=port[7][kx,ky]
            else:
                fx,fy=port[5]
                # Cell-index Bloch sector. Match the projected global DtN on this sector.
                X=np.einsum('ij,mijk->mk',ph,fx[:,tid])
                Y=np.einsum('ij,mijk->mk',ph,fy[:,tid])
                aux=np.zeros((2*len(X),2*p*p),complex)
                aux[:len(X),:p*p]=X; aux[len(X):,p*p:]=Y
                B=scale*(aux.conj().T@np.column_stack([port[3](col) for col in aux.T]))/sz
            ij=t0+j*z
            block=block+sp.csc_matrix((B.ravel(),(np.repeat(ij,len(ij)),np.tile(ij,len(ij)))),shape=block.shape)
        block.eliminate_zeros()
        factors.append(BandFactor(block,axial_order) if band else splu(block,permc_spec=reorder or "COLAMD"))
    trim();snap("bg:done")
    def pre(x):
        h=fft2(x[ids],axes=(0,1))
        for i,F in enumerate(factors):
            j,k=divmod(i,ny);h[j,k]=F.solve(h[j,k])
        y=np.empty_like(x);y[ids]=ifft2(h,axes=(0,1));return y
    rng=np.random.default_rng(71223)
    truth=rng.standard_normal(N)+1j*rng.standard_normal(N)
    b=air@truth-coeff*(mass@truth)
    for i,idx in enumerate(edges): b[idx]+=ports[i][0](truth[idx])
    inverse_check=float(np.linalg.norm(pre(b)-truth)/np.linalg.norm(truth))
    assert inverse_check < 1e-8, inverse_check
    return pre, sum(f.nnz for f in factors), inverse_check

def quadratic(v,M):
    return float(np.sqrt(max(0,np.vdot(v,M@v).real)))
