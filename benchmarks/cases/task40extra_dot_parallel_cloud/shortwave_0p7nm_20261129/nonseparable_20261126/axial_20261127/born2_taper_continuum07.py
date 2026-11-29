"""Continuum second-Born coefficient; no FEM fields, matrices, or traces as inputs."""
import json
import numpy as np
from time import monotonic
from numpy.polynomial.legendre import leggauss,legvander,legval

P,H=500/27,400/9
k=2*np.pi/.7
si=(1-.00022964609515)+8.6462375e-6j
q0=np.sin(np.deg2rad(1))
rho0=np.cos(np.deg2rad(1))
kt=np.array([0,rho0])
orders=[(-1,-46),(0,-50),(-10,-2),(10,-2),(1,-8)]
dh=si-1

def params(ij):
    ij=np.array(ij); u=kt+ij*.7/P
    rho=np.linalg.norm(u,axis=-1)
    v=np.column_stack((u/rho[:,None],np.zeros(len(ij))))
    s=np.column_stack((-v[:,1],v[:,0],v[:,2]))
    q=np.sqrt(1-rho*rho+0j); qb=np.sqrt(si-rho*rho+0j)
    Y=np.column_stack((q,1/q)); Yb=np.column_stack((qb,si/qb))
    r=(Y-Yb)/(Y+Yb)
    up=q[:,None]*v;up[:,2]=-rho
    dw=q[:,None]*v;dw[:,2]=rho
    return (q,Y,Yb,r,s,up,dw)

def Fourier(ij,z):
    G=np.array(ij)*2*np.pi/P
    esp=np.asarray(z)/H
    widths=np.column_stack((4.65-1.1*esp,3.85+.76*esp))
    ctr=np.column_stack((-.025+.15*esp,-.125+.26*esp))
    wr=widths[None,:,:]*(G[:,None,:]/(2*np.pi))
    return np.prod(widths[None,:,:]/P*np.sinc(wr)*np.exp(-1j*G[:,None,:]*ctr[None,:,:]),axis=2)

def plane(z):
    q,Y,Yb,r,s,up,dw=params([(0,0)])
    return dw*np.exp(1j*k*q*(H-z))[:,None]+up*(r[:,1]*np.exp(1j*k*q*(H+z)))[:,None]

def quadrature(nz,p):
    g,w=leggauss(p);dz=H/nz
    z=dz*(np.arange(nz)[:,None]+(g+1)/2)
    def local(lower):
        a=np.full(p,-1.) if lower else g
        b=g if lower else np.full(p,1.)
        y=(a+b)[:,None]/2+(b-a)[:,None]/2*g[None,:]
        inv=np.linalg.inv(legvander(g,p-1))
        interp=legvander(y,p-1)@inv
        return y,(dz/4)*(b-a)[:,None]*w[None,:],interp
    return z.ravel(),g,w*dz/2,dz,local(True),local(False)

def output_setup(target,z):
    q,Y,Yb,r,s,up,dw=params(target)
    pplus=up/q[:,None];pminus=dw/q[:,None]
    phase=lambda zz:np.exp(1j*k*q[:,None]*zz)
    sw=np.stack((s,pplus),axis=1);rw=np.stack((s,pminus),axis=1)
    return (sw[:,:,None,:]*phase(H-z)[:,None,:,None]+(rw*r[:,:,None])[:,:,None,:]*phase(H+z)[:,None,:,None],
            (rw*(1-r)[:,:,None])[:,:,None,:]*phase(z)[:,None,:,None],Y,Yb)

def evaluate(cutoff,nz,p,slab=False,classify=False):
    z,g,w,dz,L,R=quadrature(nz,p)
    target=[(0,0)] if slab else orders
    WT,WB,Y,Yb=output_setup(target,z)
    E=plane(z)
    F=(lambda ij:np.ones((len(ij),len(z)))) if slab else (lambda ij:Fourier(ij,z))
    integ=lambda W,J:np.einsum('mpzc,mzc,z->mp',W,J,np.tile(w,nz),optimize=False)
    src=dh*F(target)[:,:,None]*E[None,:,:]
    coeff=lambda X:(1j*k/2*integ(WT,X)/Y,1j*k/2*integ(WB,X)/Yb)
    first=coeff(src)
    # E1 = G_background (delta-epsilon E0); sum all intermediate Fourier orders.
    ij=np.array([(0,0)] if slab else [(i,j) for i in range(-cutoff,cutoff+1) for j in range(-cutoff,cutoff+1)])
    acc=np.zeros((len(target),len(z),3),complex)
    keys=('specular','prop_q_lt_0.15_nonzero','prop_q_0.15_to_0.5','prop_q_ge_0.5','evanescent')
    pieces={k:np.zeros_like(acc) for k in keys} if classify else None
    for K in range(0,len(ij),64):
        batch=ij[K:K+64]; q,_,_,r,s,up,dw=params(batch)
        J=(dh*F(batch)[:,:,None]*E[None,:,:]).reshape(len(batch),nz,p,3)
        obs=(g+1)/2*dz
        e_step=np.exp(1j*k*q*dz)
        def cumulative(pol,lower):
            proj=np.einsum('mqxc,msc->mqxs',J,pol,optimize=False)
            off=dz-obs if lower else obs
            f=np.exp(1j*k*q[:,None]*off)*w
            seg=np.einsum('mx,mqxs->mqs',f,proj,optimize=False)
            side=np.empty_like(seg)
            total=np.zeros_like(seg[:,0,:])
            for i in (range(nz) if lower else range(nz-1,-1,-1)):
                side[:,i,:]=total
                total=total*e_step[:,None]+seg[:,i,:]
            y,weights,interp=L if lower else R
            delta=(g[:,None]-y if lower else y-g[:,None])*dz/2
            local=np.einsum('mai,aij->maj',np.exp(1j*k*q[:,None,None]*delta)*weights,interp,optimize=False)
            fromside=np.exp(1j*k*q[:,None]*(obs if lower else dz-obs))
            val=side[:,:,None,:]*fromside[:,None,:,None]+np.einsum('mab,mqbs->mqas',local,proj,optimize=False)
            return val.reshape(len(batch),len(z),2),total
        ups=np.stack((s,up),axis=1); dws=np.stack((s,dw),axis=1)
        upsum,_=cumulative(ups,True); dwsum,at0=cumulative(dws,False)
        mirror=np.exp(1j*k*q[:,None]*z)*np.ones((1,len(z)))
        field=(np.einsum('mzs,msc->mzc',upsum+mirror[:,:,None]*(r*at0)[:,None,:],ups,optimize=False)+
               np.einsum('mzs,msc->mzc',dwsum,dws,optimize=False))*(1j*k/(2*q[:,None,None]))
        # Contact part of Maxwell's dyadic Green distribution.
        field[:,:,2]-=J.reshape(len(batch),len(z),3)[:,:,2]
        if classify:
            spec=(batch==0).all(axis=1)
            labels=np.select((spec,(q.real>0)&(q.real<.15),(q.real>=.15)&(q.real<.5),q.real>=.5),(0,1,2,3),default=4)
        for a,mn in enumerate(target):
            weight=dh*F(np.array(mn)-batch)
            acc[a]+=np.einsum('mz,mzc->zc',weight,field,optimize=False)
            if classify:
                for h,key in enumerate(keys):
                    mask=labels==h
                    pieces[key][a]+=np.einsum('mz,mzc->zc',weight[mask],field[mask],optimize=False)
    if classify:return np.array(first),np.array(coeff(acc)),{key:np.array(coeff(v)) for key,v in pieces.items()}
    return np.array(first),np.array(coeff(acc))

def slab_exact(t):
    e=1+t*dh;q=np.sqrt(e-rho0*rho0+0j)
    Y0=1/q0; Y=e/q; Yb=si/np.sqrt(si-rho0*rho0+0j)
    f=np.exp(1j*k*q*H)
    r01=(Y0-Y)/(Y0+Y);r12=(Y-Yb)/(Y+Yb)
    den=1+r01*r12*f*f
    return q0*np.array([(r01+r12*f*f)/den,(1+r01)*(1+r12)*f/den])

def main():
    import sys
    enc=lambda v:np.stack((v.real,v.imag),axis=-1).tolist()
    first,second=evaluate(0,100,6,True)
    f=slab_exact
    def derivative(h,j):
        return ((f(h)-f(-h))/(2*h) if j==1 else (f(h)+f(-h)-2*f(0))/(2*h*h))
    err=[]
    for j,vals in enumerate((first,second),1):
        ex=(4*derivative(.003,j)-derivative(.006,j))/3
        err.append(np.linalg.norm(vals[:,0,1]-ex)/np.linalg.norm(ex))
        assert err[-1]<2e-5,(j,err,vals,ex)
    print('uniform slab different scheme relative',err,flush=True)
    out={'slab_relative_errors':err,'orders':orders,'cases':{}}
    tasks=[tuple(map(int,v.split(','))) for v in sys.argv[1:]] or [(56,180,5),(72,180,5),(96,180,5),(120,180,5),(96,250,6)]
    for cutoff,nz,p in tasks:
        t=monotonic()
        a,b=evaluate(cutoff,nz,p)
        out['cases'][str((cutoff,nz,p))]={'first':enc(a),'second':enc(b),'elapsed_seconds':monotonic()-t}
        print(cutoff,nz,p,round(monotonic()-t,3),'relative second vectors',np.linalg.norm(b,axis=2)/np.linalg.norm(a,axis=2),flush=True)
        with open('born2_taper_continuum07.json','w') as f:json.dump(out,f,indent=2)
if __name__=='__main__':main()
