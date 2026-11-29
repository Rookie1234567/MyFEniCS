"""FEM and reciprocal readouts on the same physical smooth two-slab reference."""
import json,sys,time
from pathlib import Path
import numpy as np
from scipy import sparse as sp
from scipy.sparse.linalg import gmres,LinearOperator
from resource import getrusage,RUSAGE_SELF
import bg07
from shift_witness import mats
from physical_bloch_basis_20261127 import forms,projection,basis_quadrature
from grouped_port_20261127 import make_port
from tensor_volume_20261127 import Tensor,fft_inverse
import smooth3d_reference07 as f

def run(p,nx,ny,nlz,M=6,pc="band",uniform=False):
    P,k,H,Si=f.P,f.k,f.H,f.Si
    area=P.prod()
    if uniform:
        if nlz%8: raise ValueError("Uniform mesh needs nlz divisible by 8")
        counts=[nlz*7//8,nlz*9//8]
    else: counts=[nlz,nlz]
    limb=np.r_[0,np.cumsum(counts)]
    zedge=np.concatenate([np.linspace(f.interfaces[i],f.interfaces[i+1],m+1)[:m] for i,m in enumerate(counts)]+[[H]])
    if uniform: assert np.allclose(np.diff(zedge),H/(2*nlz),rtol=1e-12,atol=1e-14)
    widths=np.diff(zedge); nz=len(widths)
    tick=time.monotonic()
    axes=(forms(p,nx,P[0]/nx,k*f.kt[0],1.),forms(p,ny,P[1]/ny,k*f.kt[1],1.),mats(p,widths))
    shapes=[(p*nx,p*ny,p*nz+1)]*2+[(p*nx,p*ny,p*nz)]
    B=Tensor(axes,shapes)
    size=int(sum(B.sizes))
    ids=np.arange(np.prod(shapes[0])).reshape(shapes[0]);s=[np.r_[ids[:,:,j].ravel(),ids[:,:,j].ravel()+B.sizes[0]] for j in [0,-1]]
    orders=f.modes(M)
    hx,ex=projection(p,nx,P[0]/nx,0.,(2*np.pi/P[0])*np.arange(-M,M+1),24,1.)
    hy,ey=projection(p,ny,P[1]/ny,0.,(2*np.pi/P[1])*np.arange(-M,M+1),24,1.)
    tx=np.kron(ex[:,:p],hy[:,:p]);ty=np.kron(hx[:,:p],ey[:,:p]);xy,_,_,_,qa,qs,_,_,Q=f.parameters(orders)
    x,y=xy.T
    def port(q):return make_port(tx,ty,*orders.T,p,nx,ny,-1j*k*area,q+x*x/q,q+y*y/q,x*y/q)
    ports=[port(qs),port(qa)]
    N=len(orders); j=N//2
    incoming=np.zeros(2*N,complex);incoming[[j,j+N]]=f.inc
    def adm_a(v):
        a,b=v.reshape(2,-1); w=(x*a+y*b)/qa
        return np.r_[qa*a+x*w,qa*b+y*w]
    rhs=np.zeros(size,complex);rhs[s[-1]]=2*(-1j*k*area)*ports[-1][2](adm_a(incoming))

    # Weighted one-dimensional mass factors using exact Fourier profile, not a raster.
    ga,w,Hn,_,He=basis_quadrature(p,2*p+8)
    def latmass(L,n,ell):
        h=L/n; out=[]
        for b in (Hn,He):
            m=b.shape[1]; jj=(np.arange(n)[:,None]*p+np.arange(m)[None,:])%(n*p)
            q=(ga+1)*h/2
            wq=w*h/2*np.exp(2j*np.pi*ell*q/L)
            cell=b.T@(wq[:,None]*b)
            phase=np.exp(2j*np.pi*ell*(np.arange(n)*h/L-.5))
            r,c=np.broadcast_arrays(jj[:,:,None],jj[:,None,:])
            out.append(sp.csr_matrix(((phase[:,None,None]*cell).ravel(),(r.ravel(),c.ravel())),shape=(n*p,n*p)))
        return out
    wm0={ell:latmass(P[0],nx,ell) for ell in [-1,0,1]}
    wm1={ell:latmass(P[1],ny,ell) for ell in [-1,0,1]}
    zm=[]
    for j in [0,1]:
        A,_,C,_=mats(p,widths,selected=range(limb[j],limb[j+1]))
        zm.append((sp.csr_matrix(A),sp.csr_matrix(C)))
    def act(u):
        result=B.apply(u,k*k)
        source=B.views(u); dest=B.views(result)
        for j,terms in enumerate(f.prof):
            for mn,c in terms.items():
              for v in range(3):
                matrices=[wm0[mn[0]][v==0],wm1[mn[1]][v==1],zm[j][v==2]]
                d=source[v]
                for aa in [2,1,0]:
                    e=np.moveaxis(d,aa,0)
                    val=matrices[aa]@e.reshape(e.shape[0],-1)
                    d=np.moveaxis(val.reshape(e.shape),0,aa)
                dest[v][:]-=k*k*f.de*c*d
        for ix,i in enumerate(s):result[i]+=ports[ix][0](u[i])
        return result
    # For this independent validation only: choose a bounded conventional one-level
    # banded background inverse (z slabs have unequal heights). Old pilot used chunked.
    packed=[(a[0],None,None,None,None,None,None,a[3]) for a in ports]
    pcdiag={}
    pre,payload,pc_accuracy=fft_inverse(B,packed,nx,ny,nz,p,k*k*(1+.49*f.de),pc=pc,
                                      diagnostics=pcdiag,localz=mats(p,[H/nz]) if uniform else None)
    t1=time.monotonic();trace=[]
    op=LinearOperator((size,size),matvec=lambda x:act(pre(x)),dtype=complex)
    y,info=gmres(op,rhs,rtol=5e-14,restart=12,maxiter=3,callback=trace.append,callback_type='pr_norm')
    u=pre(y);del pre,op,y
    res=np.linalg.norm(act(u)-rhs)/np.linalg.norm(rhs)
    assert info==0 and res<2e-12,(info,res)
    incoming_out=[ports[1][1](u[s[1]])-incoming,ports[0][1](u[s[0]])]
    modes=[list(map(tuple,orders)).index(a) for a in f.targets]
    traced=np.array([np.einsum('mij,mj->mi',Q,v.reshape(2,-1).T)[modes] for v in incoming_out])

    # Re-integrate the same physical E_h with exact reciprocal planar fields.
    tar=np.array(f.targets);xy,rho,v,s0,q,qs,Ya,Ys,Q=f.parameters(tar)
    r=(Ya-Ys)/(Ya+Ys)
    s3=np.column_stack([s0,np.zeros(len(tar))])
    d3=np.stack([s3,np.column_stack([v,-rho/q])],axis=1);u3=np.stack([s3,np.column_stack([v,rho/q])],axis=1)
    scat=np.zeros_like(traced)
    view=B.views(u)
    for zslab in [0,1]:
      for mn,c in f.prof[zslab].items():
        dif=tar-np.array(mn)
        Ax=projection(p,nx,P[0]/nx,0.,dif[:,0]*2*np.pi/P[0],2*p+10,1.)
        Ay=projection(p,ny,P[1]/ny,0.,dif[:,1]*2*np.pi/P[1],2*p+10,1.)
        ax_field=[np.einsum('mi,mj,ijk->mk',Ax[v==0],Ay[v==1],fld,optimize=True) for v,fld in enumerate(view)]
        for j in range(limb[zslab],limb[zslab+1]):
          h=widths[j]; z=zedge[j]+(ga+1)*h/2
          down=np.exp(1j*k*q[:,None]*(H-z))
          up=np.exp(1j*k*q[:,None]*(H+z)); back=np.exp(1j*k*q[:,None]*z)
          Re=d3[:,:,None,:]*down[:,None,:,None]+(u3*r[:,:,None])[:,:,None,:]*up[:,None,:,None]
          Tr=(u3*(1-r)[:,:,None])[:,:,None,:]*back[:,None,:,None]
          for v in range(3):
            basis=He if v==2 else Hn; zslice=slice(j*p,j*p+basis.shape[1])
            Ev=ax_field[v][:,zslice]@basis.T
            for side,weights in enumerate([Re,Tr]):
                scat[side]+=f.de*c*np.einsum('mpq,mq,q->mp',weights[:,:,:,v],Ev,w*h/2)
    integ=scat*(1j*k/2)/np.stack([Ya,Ys])
    # Zeroth order has a direct planar background.
    spec=f.parameters([(0,0)])
    local_inc=spec[-1][0]@f.inc
    rr=r[0]
    integ[0,0]+=rr*local_inc*np.exp(2j*k*q[0]*H)
    integ[1,0]+=(1+rr)*local_inc*np.exp(1j*k*q[0]*H)
    def enc(x):return np.stack((x.real,x.imag),axis=-1).tolist()
    truth=np.asarray(json.loads(Path('smooth3d_ref07_m6.json').read_text())['coeff'])
    truth=truth[...,0]+1j*truth[...,1]
    q0=np.sin(f.alpha)
    pows=lambda v:(abs(v)**2*np.stack([Ya,Ys]).real).sum(-1)/q0
    rel=lambda a:np.linalg.norm(a-truth,axis=-1)/np.linalg.norm(truth,axis=-1)
    result=dict(p=p,nx=nx,ny=ny,nlz=nlz,M=M,ndof=size,uniform=uniform,pc=pc,payload_bytes=payload,pc_diagnostics=pcdiag,
                relative_residual=res,iterations=len(trace),pc_audit=pc_accuracy,setup_s=t1-tick,
                elapsed_s=time.monotonic()-tick,peak_kib=getrusage(RUSAGE_SELF).ru_maxrss,
                order=f.targets,trace_coeff=enc(traced),reciprocal_coeff=enc(integ),
                ref_power=pows(truth).tolist(),trace_power=pows(traced).tolist(),reciprocal_power=pows(integ).tolist(),
                trace_rel=rel(traced).tolist(),reciprocal_rel=rel(integ).tolist())
    return result

if __name__=='__main__':
    p,nx,ny,nlz=map(int,sys.argv[1:5]);M=int(sys.argv[5]) if len(sys.argv)>5 else 6
    pc=sys.argv[6] if len(sys.argv)>6 else "band"
    uniform=(len(sys.argv)>7 and sys.argv[7]=="uniform")
    out=run(p,nx,ny,nlz,M,pc,uniform)
    suffix=f"_{pc}_uniform" if uniform else ""
    outpath=f'smooth3d_fem07_p{p}_{nx}_{ny}_{nlz}_M{M}{suffix}.json'
    Path(outpath).write_text(json.dumps(out,indent=2))
    print(json.dumps(out,indent=2))
