import numpy as np
from scipy.fft import fft2,ifft2

def make_port(tx,ty,ms,ns,p,nx,ny,scale,h1,h2,hv):
    """Exact uniform-cell trace factorization (physical orders alias by FFT index)."""
    q=p*p; L=len(ms)
    ix=ms%nx;iy=ns%ny
    cells=nx*ny
    def unpack(v):
        return v.reshape(2,nx,p,ny,p).transpose(1,3,0,2,4).reshape(nx,ny,2*q)
    def pack(v):
        return v.reshape(nx,ny,2,p,p).transpose(2,0,3,1,4).reshape(-1)
    def pair(A,u): return np.einsum('li,li->l',A,u)
    def proj(v):
        h=fft2(unpack(v),axes=(0,1))[ix,iy]
        return np.r_[pair(tx,h[:,:q]),pair(ty,h[:,q:])]
    def adj(v):
        f=np.zeros((nx,ny,2*q),complex)
        np.add.at(f[:,:,:q],(ix,iy),tx.conj()*v[:L,None])
        np.add.at(f[:,:,q:],(ix,iy),ty.conj()*v[L:,None])
        return pack(ifft2(f,axes=(0,1))*cells)
    B=np.zeros((nx,ny,2*q,2*q),complex)
    def accumulate(r,c,L,R,h):
        np.add.at(B[:,:,r,c],(ix,iy),L.conj()[:,:,None]*R[:,None,:]*(scale*cells*h)[:,None,None])
    a,b=slice(0,q),slice(q,2*q)
    accumulate(a,a,tx,tx,h1);accumulate(a,b,tx,ty,hv)
    accumulate(b,a,ty,tx,hv);accumulate(b,b,ty,ty,h2)
    def action(v):
        h=fft2(unpack(v),axes=(0,1))
        w=np.einsum('ijab,ijb->ija',B,h)
        return pack(ifft2(w,axes=(0,1)))
    return action,proj,adj,B,tx.nbytes+ty.nbytes+B.nbytes
