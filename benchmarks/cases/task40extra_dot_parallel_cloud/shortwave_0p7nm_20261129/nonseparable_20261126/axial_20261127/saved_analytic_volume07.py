"""Continuous planar Green postprocessing of the saved three-dimensional fields."""
import json,sys
import numpy as np
from numpy.polynomial.legendre import leggauss,legvander,Legendre
from scipy.interpolate import BarycentricInterpolator
from time import monotonic
from resource import getrusage,RUSAGE_SELF
from flat_transfer07_banded import b

MODES=np.array([[-1,-46],[0,-50],[-10,-2],[10,-2],[1,-8]])
def work(tag,extra=0):
    d=json.loads((b.D/(tag+'.json')).read_text())
    p=d['p'];N=np.array([d['nx'],d['ny'],d['nz']])
    P,H,k,si=b.P,b.H,b.k,b.si
    h=np.array([P,P,H])/N
    carrier=d.get('carrier',1.); off=d.get('taper_y_offset_nm',0.)
    g,f=np.deg2rad([d['graze'],d['phi']])
    kt=k*np.cos(g)*np.array([np.cos(f),np.sin(f)])
    G=MODES*2*np.pi/P
    kfrac=(1-carrier)*kt
    xy=(kt+G)/k
    rho=np.linalg.norm(xy,axis=1)
    q=np.sqrt(1-rho*rho+0j);qs=np.sqrt(si-rho*rho+0j)
    assert np.all(q.real>0)
    v=xy/rho[:,None];s=np.column_stack((-v[:,1],v[:,0]))
    Ya=np.column_stack((q,1/q));Ys=np.column_stack((qs,si/qs))
    r=(Ya-Ys)/(Ya+Ys)
    st=np.column_stack((s,np.zeros(len(MODES))))
    pd=np.column_stack((v,-rho/q));pu=np.column_stack((v,rho/q))
    U=np.stack((st,pu),axis=1);D=np.stack((st,pd),axis=1)
    def zfields(z):
        down=np.exp(1j*k*q[:,None]*(H-z[None,:]))
        up=np.exp(1j*k*q[:,None]*(H+z[None,:]))
        from_below=np.exp(1j*k*q[:,None]*z[None,:])
        return (D[:,:,None,:]*down[:,None,:,None]+(U*r[:,:,None])[:,:,None,:]*up[:,None,:,None],
                (U*(2*Ys/(Ya+Ys))[:,:,None])[:,:,None,:]*from_below[:,None,:,None])
    def bounds(z):
        return (P/2+np.array([-2.35,2.3,-2.05+off,1.8+off])+np.asarray(z)[...,None]/H*np.array([.7,-.4,-.12,.64])).reshape(np.shape(z)+(2,2))
    lo,hi=bounds(0.),bounds(H)
    edges=[h[2]*np.arange(N[2]+1)]
    for j in range(2):
        e=h[j]*np.arange(1,N[j])
        for a,c in zip(lo[j],hi[j]):
            u=e[(a-e)*(c-e)<0]
            edges.append(H*(u-a)/(c-a))
    edges=np.unique(np.concatenate(edges))
    lt,lw=leggauss(p+4+extra);zt,zw=leggauss(3*p+5+extra)
    nodes=np.r_[-1.,Legendre.basis(p).deriv().roots(),1.]
    basis=BarycentricInterpolator(nodes,np.eye(p+1),axis=0,rng=0)
    with np.load(b.D/(tag+'.npz')) as file: u,rr,tt=(file[i] for i in ('u','top','bottom'))
    nx,ny,nz=N*p
    sizes=[(nx,ny,nz+1)]*2+[(nx,ny,nz)]
    shaped=[v.reshape(sh) for v,sh in zip(np.split(u,np.cumsum(list(map(np.prod,sizes)))[:-1]),sizes)]
    R,T=np.zeros((2,len(MODES),2),complex)
    poly=lambda x: (basis(x),legvander(x,p-1))
    total_vol=0.;count=0
    for a0,b0 in zip(edges,edges[1:]):
      iz=min(int((a0+b0)/2/h[2]),N[2]-1)
      z=(a0+b0)/2+(b0-a0)/2*zt
      clip=bounds(z)
      Z=poly(2*(z/h[2]-iz)-1)
      Zr,Zt=zfields(z)
      low=np.maximum(np.floor(clip[:,:,0].min(axis=0)/h[:2]).astype(int),0)
      high=np.minimum(np.floor(clip[:,:,1].max(axis=0)/h[:2]).astype(int),N[:2]-1)
      for i in range(low[0],high[0]+1):
       for j in range(low[1],high[1]+1):
        xy0=np.array([i,j])*h[:2]
        low2=np.maximum(clip[:,:,0],xy0); high2=np.minimum(clip[:,:,1],xy0+h[:2])
        wi=(high2-low2)/2
        if wi.min()<=0:continue
        count+=1
        total_vol+=np.dot(zw,4*wi.prod(axis=1))*(b0-a0)/2
        pts=(low2+high2)[:,:,None]/2+wi[:,:,None]*lt[None,None,:]
        ref=2*(pts-xy0[None,:,None])/h[None,:2,None]-1
        side=[]
        for ax in range(2):
            osc=np.exp(-1j*(G[:,ax,None,None]*(pts[None,:,ax,:]-P/2)+kfrac[ax]*(pts[None,:,ax,:]-xy0[ax])))
            side.append(tuple(np.einsum('mql,q,qli,l->mqi',osc,wi[:,ax],v,lw,optimize=False)
                         *np.exp(1j*kfrac[ax]*h[ax]*np.arange(v.shape[-1])/p)
                         for v in poly(ref[:,ax,:])))
        for c in range(3):
            ids=[a*p+np.arange(p+(ax!=c)) for ax,a in enumerate((i,j,iz))]
            ids[0]%=nx;ids[1]%=ny
            uu=shaped[c][np.ix_(*ids)]
            izval=np.einsum('ijk,qk->qij',uu,Z[c==2],optimize=False)
            integ=np.einsum('mqi,mqj,qij->mq',side[0][c==0],side[1][c==1],izval,optimize=False)
            for O,W in [(R,Zr),(T,Zt)]:
                O+=np.einsum('mq,mpq,q->mp',integ,W[:,:,:,c],zw*(b0-a0)/2,optimize=False)
    C=1j*k*(si-1)/(2*P*P)
    R*=C/Ya; T*=C/Ys
    res={}
    enc=lambda a:np.stack((a.real,a.imag),axis=-1).tolist()
    for i,(m,n) in enumerate(MODES.tolist()):
        row=(m+32)*121+n+60
        Q=np.vstack((s[i],v[i]))
        base_R=Q@rr[[row,row+len(rr)//2]]
        base_T=Q@tt[[row,row+len(tt)//2]]
        res[str((m,n))]={}
        for l,a0,a1,Y in [('R',base_R,R[i],Ya[i]),('T',base_T,T[i],Ys[i])]:
            norm=np.linalg.norm
            pows=lambda x:float(np.dot(Y.real,abs(x)**2)/np.sin(g))
            res[str((m,n))][l]=dict(trace=enc(a0),analytic_volume=enc(a1),trace_power=pows(a0),volume_power=pows(a1),
                                  complex_diff=float(norm(a1-a0)),ratio=float(norm(a1)/norm(a0)),
                                  complex_rel=float(norm(a1-a0)/norm(a0)))
    return dict(volume=total_vol,volume_difference=total_vol-d['cut_volume_nm3'] if 'cut_volume_nm3'in d else None,segments=count,results=res)

if __name__=='__main__':
    tags=('p3_chunk07_degree','p3_chunk07_y52','p3_chunk07_carrier98','p2_chunk07_space')
    out={}
    dest='saved_analytic_volume07.json' if len(sys.argv)==1 else 'saved_analytic_volume07_extra.json'
    for tag in (sys.argv[1:] or tags+('p3_chunk07_degree',)):
        t=monotonic()
        extra=4 if tag in out else 0
        key=tag+('_quadref' if extra else '')
        out[key]=work(tag,extra)
        (b.D/dest).write_text(json.dumps(out,indent=2))
        print(key,'sec',round(monotonic()-t,2),'HWM KiB',getrusage(RUSAGE_SELF).ru_maxrss,
          'volerr',out[key]['volume_difference'],{mn:[[float(f"{j[x]:.3g}") for x in ('trace_power','volume_power','complex_rel')] for j in K.values()] for mn,K in out[key]['results'].items()},flush=True)
