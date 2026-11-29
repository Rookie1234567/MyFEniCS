"""Nonzero-Bloch H(curl) two-level preconditioner unit audit with physical DtN aliases."""
from pathlib import Path
from time import monotonic
import json,numpy as np
from scipy import sparse as sp
from scipy.sparse.linalg import splu,gmres,LinearOperator
from scipy.interpolate import BarycentricInterpolator
from numpy.polynomial.legendre import leggauss,legvander,Legendre
import bg07
import smooth3d_reference07 as f
from shift_witness import mats
from physical_bloch_basis_20261127 import forms,projection
from tensor_volume_20261127 import Tensor,kron_terms,fft_inverse
from grouped_port_20261127 import make_port

def run():
    start=monotonic()
    p,nx,ny,nz=2,3,4,8
    Lx,Ly=f.P; H=f.H; k=f.k; area=Lx*Ly; z=nz*p
    eps0=1.016+0.001j
    orders=f.modes(3)
    a=(1,-1); second=(-2,-1)
    assert a[0]%nx==second[0]%nx and a[1]%ny==second[1]%ny
    ax=forms(p,nx,Lx/nx,k*f.kt[0],1.);ay=forms(p,ny,Ly/ny,k*f.kt[1],1.)
    az=mats(p,[H/nz]*nz)
    shapes=[(nx*p,ny*p,z+1)]*2+[(nx*p,ny*p,z)]
    B=Tensor((ax,ay,az),shapes)
    ndof=sum(B.sizes)
    e2=np.arange(B.sizes[0]).reshape(shapes[0])
    take=[np.r_[e2[:,:,j].ravel(),e2[:,:,j].ravel()+B.sizes[0]] for j in (0,-1)]
    sx=2*np.pi/Lx;sy=2*np.pi/Ly
    scale=-1j*k*area

    # Full analytic-in-piece integrals assembled independently of the FFT
    # packer and projection() routine (different quadrature and no residues).
    g,w=leggauss(39)
    nodal=BarycentricInterpolator(np.r_[-1.,Legendre.basis(p).deriv().roots(),1.],np.eye(p+1),axis=0,rng=0)(g)
    edge=legvander(g,p-1)
    def direct_x(L,n,degree,spatial):
        S=np.zeros(n*p,complex);h=L/n
        for j in range(n):
            x=(j+(g+1)/2)*h-L/2
            v=np.einsum('i,ij->j',np.exp(-1j*spatial*x)*w*h/(2*L),degree)
            for m,g0 in enumerate(v): S[(p*j+m)%(n*p)]+=g0
        return S
    C=kron_terms(B.curl+[(i,j,-k*k*eps0,*ks) for i,j,_,*ks in B.mass],shapes)
    C=C.tocsc()
    def embed(M,idx):
        m=len(idx);return sp.coo_matrix((M.ravel(),(np.repeat(idx,m),np.tile(idx,m))),shape=(ndof,ndof)).tocsc()
    def explicit_port(ids,eps,list_of_orders):
        M=np.zeros((len(ids),len(ids)),complex)
        for m,n in list_of_orders:
            xx,yy=f.kt+[m*f.lam/Lx,n*f.lam/Ly]
            q=np.sqrt(eps-xx*xx-yy*yy+0j)
            G=np.zeros((2,len(ids)),complex)
            G[0,:len(ids)//2]=np.kron(direct_x(Lx,nx,edge,m*sx),direct_x(Ly,ny,nodal,n*sy))
            G[1,len(ids)//2:]=np.kron(direct_x(Lx,nx,nodal,m*sx),direct_x(Ly,ny,edge,n*sy))
            D=q*np.eye(2)+np.outer([xx,yy],[xx,yy])/q
            M+=scale*(G.conj().T@D@G)
        return embed(M,ids)
    C=C+explicit_port(take[0],f.Si,orders)+explicit_port(take[1],1.,orders)
    Cd=splu(C)
    def pack_ports(modes):
        xr,xo=projection(p,nx,Lx/nx,0.,modes[:,0]*sx,24,1.)
        yr,yo=projection(p,ny,Ly/ny,0.,modes[:,1]*sy,24,1.)
        tx=np.einsum('mi,mj->mij',xo[:,:p],yr[:,:p]).reshape(len(modes),-1)
        ty=np.einsum('mi,mj->mij',xr[:,:p],yo[:,:p]).reshape(len(modes),-1)
        x,y=(f.kt+modes*f.lam/f.P).T
        outs=[]
        for eps in (f.Si,1.):
            q=np.sqrt(eps-x*x-y*y+0j)
            pp=make_port(tx,ty,*modes.T,p,nx,ny,scale,q+x*x/q,q+y*y/q,x*y/q)
            outs.append((pp[0],None,None,None,None,None,None,pp[3]))
        return outs
    def iv(ports):
        diag={}
        inv,_,chk=fft_inverse(B,ports,nx,ny,nz,p,k*k*eps0,pc='axial_chunk',diagnostics=diag,localz=mats(p,[H/nz]))
        assert not diag['fallback'] and not diag['chunk_fallback']
        return inv,chk
    ports=pack_ports(orders)
    badports=pack_ports(orders[(orders!=second).any(axis=-1)])
    inv,audit=iv(ports);bad,bad_audit=iv(badports)
    def base(ports,v):
        out=B.apply(v,k*k*eps0)
        for ids,p0 in zip(take,ports):out[ids]+=p0[0](v[ids])
        return out
    random=np.random.default_rng(83299)
    rand=lambda n:random.standard_normal(n)+1j*random.standard_normal(n)
    rhs=rand(ndof)
    sector=[]
    i0,j0=(a[0]%nx,a[1]%ny)
    carrier=np.exp(2j*np.pi*(i0*np.arange(nx)[:,None]/nx+j0*np.arange(ny)[None,:]/ny))
    for sh in shapes:
        detail=rand(p*p*sh[-1]).reshape(p,p,sh[-1])
        sector.append((carrier[:,None,:,None,None]*detail[None,:,None,:,:]).reshape(sh).ravel())
    target=np.concatenate(sector)
    norm=np.linalg.norm
    def rel(v,b):return float(norm(v)/norm(b))
    def leak(v):
        out=0
        for vv,sh in zip(B.views(v),shapes):
            zc=np.fft.fft2(vv.reshape(nx,p,ny,p,sh[-1]),axes=(0,2))
            zc[i0,:,j0,:,:]=0
            out+=norm(zc)**2/(nx*ny)
        return np.sqrt(out)
    def solve(act,P,b,A0):
        it=[]; op=LinearOperator((ndof,ndof),matvec=lambda x:act(P(x)),dtype=complex)
        q,code=gmres(op,b,restart=18,maxiter=3,rtol=1e-10,callback=it.append,callback_type='pr_norm')
        u=P(q)
        return {'n':len(it),'status':code,'internal_residual':rel(act(u)-b,b),'independent_residual':rel(A0@u-b,b)},u
    sol={}
    for label,b in [('random',rhs),('alias_sector',target)]:
        z1=inv(b); z2=bad(b)
        good,u1=solve(lambda v:base(ports,v),inv,b,C)
        fail,u2=solve(lambda v:base(badports,v),bad,b,C)
        sol[label]={'inverse_ref_residual':rel(C@z1-b,b),'field_vs_direct':rel(z1-Cd.solve(b),z1),
                    'dropped_mode_ref_residual':rel(C@z2-b,b),'good_gmres':good,'dropped_mode_gmres':fail}
        if label=='alias_sector':
            sol[label]['dropped_mode_cross_sector_leakage']=float(leak(C@z2-b)/norm(b))

    # Restore a real nonuniform material profile for the same physical mesh:
    # +0.12 in one vertical column within the upper half of the domain.
    xm=mats(p,[Lx/nx]*nx,phase=1.,selected=[1])
    ym=mats(p,[Ly/ny]*ny,phase=1.,selected=[2])
    zm=mats(p,[H/nz]*nz,selected=range(nz//2,nz))
    mats1=[tuple(sp.csr_matrix(v) for v in axis) for axis in (xm,ym,zm)]
    mask=Tensor(mats1,shapes)
    V=kron_terms([(i,j,-.12*k*k,*ks) for i,j,_,*ks in mask.mass],shapes)
    A0=C+V
    result,u=solve(lambda v:base(ports,v)-.12*k*k*mask.apply(v,part='mass'),inv,rhs,A0)
    truth=splu(A0).solve(rhs)
    result['field_vs_direct']=rel(u-truth,truth)
    sol['contrast']=result
    assert sol['random']['inverse_ref_residual']<1e-10
    assert sol['alias_sector']['good_gmres']['n']==1
    assert sol['alias_sector']['dropped_mode_gmres']['n']==1
    assert sol['alias_sector']['dropped_mode_ref_residual']>1e-4
    assert sol['alias_sector']['dropped_mode_cross_sector_leakage']<1e-10
    assert result['independent_residual']<1e-10 and result['field_vs_direct']<1e-8,(result,)
    sol['meta']={'ndof':int(ndof),'orders':[a,second],'residue':[i0,j0],'bloch':f.kt.tolist(),'internal_reference_audits':[audit,bad_audit],
                 'elapsed_s':monotonic()-start}
    return sol

if __name__=='__main__':
    sol=run();out=json.dumps(sol,indent=2)
    Path('independent_alias_pc07.json').write_text(out)
    print(out)
