"""Bloch-periodic H(curl) basis with physical cell-polynomials.

A DOF anchored at local fraction j/p carries exp(i k h j/p).
The periodic-gauge basis on that cell is exp(-i k x_local) times that
anchor factor and a polynomial. Values are continuous across cell joins.
"""
import numpy as np
from scipy import sparse as sp
from scipy.interpolate import BarycentricInterpolator
from numpy.polynomial.legendre import leggauss,legvander,Legendre

def phases(p,h,k):
    t=np.exp(1j*k*h*np.arange(p+1)/p)
    return t,t[:-1]

def basis_quadrature(p,q):
    t,w=leggauss(q)
    nodes=np.r_[-1.,Legendre.basis(p).deriv().roots(),1.]
    basis=BarycentricInterpolator(nodes,np.eye(p+1),axis=0,rng=0)
    return t,w,basis(t),basis.derivative(t),legvander(t,p-1)

def forms(p,n,h,k,carrier=0.):
    _,w,N,G,E=basis_quadrature(p,p+3)
    fn,fe=phases(p,h,k*(1-carrier))
    N=N*fn;G=G*fn*(2/h)+1j*(carrier*k)*N;E=E*fe
    weight=w*h/2
    def prod(A,B):return A.conj().T@(weight[:,None]*B)
    def scatter(mat):
        ia=(np.arange(n)[:,None,None]*p+np.arange(mat.shape[0])[None,:,None])%(n*p)
        ib=(np.arange(n)[:,None,None]*p+np.arange(mat.shape[1])[None,None,:])%(n*p)
        i,j,_=np.broadcast_arrays(ia,ib,mat[None])
        return sp.csr_matrix((np.broadcast_to(mat,i.shape).ravel(),(i.ravel(),j.ravel())),shape=(n*p,n*p))
    return tuple(scatter(A) for A in (prod(N,N),prod(G,G),prod(E,E),prod(E,G)))

def projection(p,n,h,k,orders,q,carrier=0.):
    g,w,N,_,E=basis_quadrature(p,q)
    k=k*(1-carrier)
    fn,fe=phases(p,h,k)
    dist=(g+1)*h/2
    P=n*h
    local=np.exp(-1j*(orders[:,None]+k)*dist)*(w*h/2/P)
    theta=np.exp(-1j*orders[:,None]*(np.arange(n)*h-P/2))
    mz=local@(N*fn);ez=local@(E*fe)
    hn=theta[...,None]*mz[:,:p][:,None,:]
    hn[:,:,0]+=np.roll(theta*mz[:,-1,None],shift=1,axis=1)
    he=theta[...,None]*ez[:,None,:]
    return hn.reshape(len(orders),n*p),he.reshape(len(orders),n*p)

def xy_cell_phases(p,nx,ny,P,kx,ky,carrier=0.):
    X=phases(p,P/nx,kx*(1-carrier));Y=phases(p,P/ny,ky*(1-carrier))
    return tuple(X[int(comp==0)][:,None]*Y[int(comp==1)][None,:] for comp in range(3))
