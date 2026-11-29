"""Independent vector Fourier/Maxwell matching for a bounded two-slab 3D benchmark."""
import numpy as np
from scipy.linalg import expm
lam=.7
k=2*np.pi/lam
P=np.array([2.1,2.35])
H=.56
interfaces=np.array([0.,.245,H])
alpha,phi=np.deg2rad([20.,65.])
kt=np.cos(alpha)*np.array([np.cos(phi),np.sin(phi)])
Si=1+(-.0002296460951501933+8.646237495554417e-6j)
def profile(base,x,y,diag,flip):
    f={(0,0):base}
    for mn,(a,t) in zip([(1,0),(0,1),(1,flip)],[x,y,diag]):
        f[mn]=a/2*np.exp(1j*t)
        f[tuple(-u for u in mn)]=f[mn].conjugate()
    return f
prof=[profile(.55,(.25,.37),(.17,-.74),(.16,.25),1),
      profile(.43,(.22,-.42),(.18,1.09),(.14,-.57),-1)]
de=.025+0.0004j
inc=np.sin(alpha)*np.array([np.cos(phi),np.sin(phi)])
targets=[(0,0),(-1,-1),(1,-2),(-2,-2),(0,-4)]
def modes(M):return np.array([(m,n) for m in range(-M,M+1) for n in range(-M,M+1)])
def parameters(mn):
    xy=kt+np.asarray(mn)*lam/P
    rho=np.linalg.norm(xy,axis=1); v=xy/rho[:,None]
    s=np.column_stack([-v[:,1],v[:,0]])
    Qa=np.sqrt(1-rho*rho+0j); Qs=np.sqrt(Si-rho*rho+0j)
    Ya=np.column_stack((Qa,1/Qa)); Ys=np.column_stack((Qs,Si/Qs))
    qpol=np.stack([s,v],axis=1)
    return xy,rho,v,s,Qa,Qs,Ya,Ys,qpol
def ref(M):
    mn=modes(M); N=len(mn)
    xy,_,_,_,qa,qs,ya,ys,Q=parameters(mn)
    X=np.diag(xy[:,0]);Y=np.diag(xy[:,1])
    I=np.eye(N,dtype=complex);Z=np.zeros_like(I)
    def adm(beta):
        x,y=xy.T
        return np.block([[np.diag(beta+x*x/beta),np.diag(x*y/beta)],[np.diag(x*y/beta),np.diag(beta+y*y/beta)]])
    J=np.block([[Z,-I],[I,Z]])
    bottom=np.hstack([J@adm(qs),np.eye(2*N)])
    top=np.hstack([-J@adm(qa),np.eye(2*N)])
    D=mn[:,None]-mn[None,:]
    T=[]
    for coeff,dz in zip(prof,np.diff(interfaces)):
        E=I.copy()
        for order,g in coeff.items():E+=de*g*np.all(D==order,axis=-1)
        IX=np.linalg.solve(E,X); IY=np.linalg.solve(E,Y)
        A=np.block([[Z,Z,X@IY,I-X@IX],
                    [Z,Z,Y@IY-I,-Y@IX],
                    [-X@Y,X@X-E,Z,Z],
                    [E-Y@Y,Y@X,Z,Z]])
        T.append((expm(-1j*k*dz/2*A),expm(1j*k*dz/2*A)))
    M8=np.vstack([np.hstack([bottom@T[0][0],np.zeros((2*N,4*N))]),
                  np.hstack([T[0][1],-T[1][0]]),
                  np.hstack([np.zeros((2*N,4*N)),top@T[1][1]])])
    j=(M*(2*M+1)+M)
    e=np.zeros(2*N,complex);e[[j,j+N]]=inc
    rhs=np.r_[np.zeros(6*N,complex),-2*J@adm(qa)@e]
    U=np.linalg.solve(M8,rhs);rr=(T[1][1]@U[4*N:])[:2*N]-e;tt=(T[0][0]@U[:4*N])[:2*N]
    R=np.einsum('mij,mj->mi',Q,rr.reshape(2,N).T);Tt=np.einsum('mij,mj->mi',Q,tt.reshape(2,N).T)
    residual=np.linalg.norm(M8@U-rhs)/np.linalg.norm(rhs)
    assert residual<2e-8,residual
    return mn,R,Tt,residual
if __name__=='__main__':
    import json
    from resource import getrusage,RUSAGE_SELF
    from time import monotonic
    prev=None
    for M in range(4,7):
        t=monotonic()
        mn,R,T,res=ref(M); j=[list(map(tuple,mn)).index(a) for a in targets]
        sig=np.stack([R[j],T[j]])
        enc=np.stack((sig.real,sig.imag),axis=-1).tolist()
        out={'M':M,'order':targets,'coeff':enc,'residual':res,
          'relative_max_vs_previous':float(np.max(np.linalg.norm(sig-prev,axis=-1)/np.linalg.norm(sig,axis=-1))) if prev is not None else None}
        with open(f'smooth3d_ref07_m{M}.json','w') as f:json.dump(out,f,indent=2)
        print(M,'secs',round(monotonic()-t,2),'rss',getrusage(RUSAGE_SELF).ru_maxrss,'res',res,
          'previous',out['relative_max_vs_previous'],'coefs',np.linalg.norm(sig,axis=-1),flush=True)
        prev=sig
