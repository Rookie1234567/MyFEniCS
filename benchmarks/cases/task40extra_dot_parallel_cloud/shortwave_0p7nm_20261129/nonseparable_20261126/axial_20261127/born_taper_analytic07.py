"""Independent first-Born check for the known tapered inclusion; not a truth solve."""
import json
import numpy as np
from numpy.polynomial.legendre import leggauss
from flat_transfer07_banded import b

P,H,k,si=b.P,b.H,b.k,b.si
g=np.deg2rad(1)
u=np.array([0.,1.])
rho0=np.cos(g);q0=np.sin(g);qs0=np.sqrt(si-rho0*rho0+0j)
r0=(1/q0-si/qs0)/(1/q0+si/qs0)
def work(quad):
    z,w=leggauss(quad);z=(z+1)*H/2;w=w*H/2
    bbox=P/2+np.array([-2.35,2.3,-2.05,1.8])+z[:,None]/H*np.array([.7,-.4,-.12,.64])
    lo,hi=bbox[:,::2],bbox[:,1::2]
    e=np.exp(1j*k*q0*(H-z))[:,None]*np.r_[q0*u,rho0]+r0*np.exp(1j*k*q0*(H+z))[:,None]*np.r_[q0*u,-rho0]
    out={}
    modes=[(-1,-46),(0,-50),(-10,-2),(10,-2),(1,-8)]
    for m,n in modes:
        G=(2*np.pi/P)*np.array([m,n])
        lat=np.prod((hi-lo)*np.sinc((hi-lo)*G/(2*np.pi))*np.exp(-1j*((lo+hi)/2-P/2)*G),axis=1)
        vec=rho0*u+G/k
        rho=np.linalg.norm(vec);v=vec/rho
        q=np.sqrt(1-rho*rho+0j);qs=np.sqrt(si-rho*rho+0j)
        Y=np.array([q,1/q]);YS=np.array([qs,si/qs]);r=(Y-YS)/(Y+YS)
        s=np.r_[-v[1],v[0],0.]
        vd=np.stack((s,np.r_[v,-rho/q]));vu=np.stack((s,np.r_[v,rho/q]))
        wd=w*lat*np.exp(1j*k*q*(H-z));wu=w*lat*np.exp(1j*k*q*(H+z));wt=w*lat*np.exp(1j*k*q*z)
        C=1j*k*(si-1)/(2*P*P)
        R=C/Y*(vd@(wd@e)+r*(vu@(wu@e)));T=C/YS*(1-r)*(vu@(wt@e))
        enc=lambda a:np.stack((a.real,a.imag),axis=-1).tolist()
        out[str((m,n))]={'R':enc(R),'T':enc(T),'R_power':Y.real@abs(R)**2/q0,'T_power':YS.real@abs(T)**2/q0}
    return out
if __name__=='__main__':
    a,b1=work(160),work(240)
    worst=max(abs(np.array(a[m][p])-np.array(b1[m][p])).max() for m in a for p in ('R','T'))
    assert worst<1e-13,worst
    print(worst,{m:(v['R_power'],v['T_power']) for m,v in b1.items()})
    (b.D/'born_taper_analytic07.json').write_text(json.dumps({'quad_max_complex_part_diff':worst,'orders':b1},indent=2))
