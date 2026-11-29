"""A background sector diagnostic, not a replacement of the fine 3-D solve."""
from pathlib import Path
import sys,json,numpy as np
from scipy import sparse as sp
from scipy.sparse.linalg import splu
D=Path(__file__).resolve().parent
sys.path[:0]=[str(D.parent),str(D.parent.parent)]
import fem5_offangle_audit_refine as old
from shift_witness import mats
from tensor_volume_20261127 import forms,kron_terms
from grouped_port_20261127 import make_port
from numpy.polynomial.legendre import leggauss
p=3;nx=50;nz=85;mm=32;nn=60
P=old.PER;H=2*old.HALF;si=old.SI;k=2*np.pi/.7
g=np.deg2rad(1.);phi=np.pi/2
az=tuple(sp.csr_matrix(v) for v in mats(p,[H/nz]*nz))
z=p*nz; shapes=[(p,p,z+1),(p,p,z+1),(p,p,z)]
edge=np.r_[np.arange(p*p)*(z+1),p*p*(z+1)+np.arange(p*p)*(z+1)]
t,w=leggauss(3);t=(t+1)*.5
vol=H*.5*np.dot(w,(4.65-1.1*t)*(3.85+.76*t))
frac=vol/(P*P*H)
def ops(ny,nz_new=nz,carrier=1.):
    z=p*nz_new
    az=tuple(sp.csr_matrix(v) for v in mats(p,[H/nz_new]*nz_new))
    shapes=[(p,p,z+1),(p,p,z+1),(p,p,z)]
    edge=np.r_[np.arange(p*p)*(z+1),p*p*(z+1)+np.arange(p*p)*(z+1)]
    ax=old.cmats((p,)*nx,[P/nx]*nx,k*np.cos(g)*np.cos(phi))
    ay=old.cmats(p,[P/ny]*ny,k*np.cos(g)*np.sin(phi))
    if carrier!=1.:
        from physical_bloch_basis_20261127 import forms as xyforms,projection
        ax=tuple(t.toarray() for t in xyforms(p,nx,P/nx,k*np.cos(g)*np.cos(phi),carrier))
        ay=tuple(t.toarray() for t in xyforms(p,ny,P/ny,k*np.cos(g)*np.sin(phi),carrier))
    def reduce(ax,n,j):
        ph=np.exp(2j*np.pi*j*np.arange(n)/n)
        return [sp.csr_matrix(np.einsum('ijk,j->ik',np.asarray(v[:p]).reshape(p,n,p),ph)) for v in ax]
    ms=np.arange(-mm,mm+1);ns=np.arange(-nn,nn+1)
    x,y=np.meshgrid(np.cos(g)*np.cos(phi)+ms*.7/P,np.cos(g)*np.sin(phi)+ns*.7/P,indexing='ij')
    x=x.ravel();y=y.ravel()
    hx,ex=old.fm((p,)*nx,[P/nx]*nx,ms*2*np.pi/P,1.,35)
    hy,ey=old.fm(p,[P/ny]*ny,ns*2*np.pi/P,1.,35)
    if carrier!=1.:
        hx,ex=projection(p,nx,P/nx,k*np.cos(g)*np.cos(phi),ms*2*np.pi/P,35,carrier)
        hy,ey=projection(p,ny,P/ny,k*np.cos(g)*np.sin(phi),ns*2*np.pi/P,35,carrier)
    tx=np.kron(ex[:,:p],hy[:,:p]);ty=np.kron(hx[:,:p],ey[:,:p])
    blocks=[]
    for e in (si,1.):
        beta=np.sqrt(e-x*x-y*y+0j)
        blocks.append(make_port(tx,ty,np.repeat(ms,len(ns)),np.tile(ns,len(ms)),p,nx,ny,-1j*k*P*P,beta+x*x/beta,beta+y*y/beta,x*y/beta)[3])
    def sector(m,n,extra_loss=0.):
        i,j=m%nx,n%ny
        curl,mass=forms(reduce(ax,nx,i),reduce(ay,ny,j),az)
        k2=k*k*(1+(si-1)*frac+1j*extra_loss)
        A=kron_terms(curl+[(a,b,-k2,*c) for a,b,_,*c in mass],shapes)
        for h,B in enumerate(blocks):
            q=edge+h*z
            A=A+sp.csr_matrix((B[i,j].ravel(),(np.repeat(q,len(q)),np.tile(q,len(q)))),shape=A.shape)
        return A.tocsc()
    def output(v,m,n,h):
        q=edge+h*z
        v=v[q]
        i=np.ravel_multi_index((m+mm,n+nn),(2*mm+1,2*nn+1))
        return np.r_[tx[i]@v[:p*p],ty[i]@v[p*p:]]
    def incident(m=0,n=0):
        idx=np.ravel_multi_index((m+mm,n+nn),(2*mm+1,2*nn+1))
        xx,yy=x[idx],y[idx];w=np.sqrt(1-xx*xx-yy*yy+0j)
        v=np.sin(g)*np.array([np.cos(phi),np.sin(phi)])
        Y=w*v+np.array([xx,yy])*np.dot([xx,yy],v)/w
        f=np.zeros(3*p*p*z+2*p*p,complex)
        f[edge+z]=2*(-1j*k*P*P)*nx*ny*np.r_[tx[idx].conj()*Y[0],ty[idx].conj()*Y[1]]
        return f,v
    def flux(v,m,n,e=1.):
        idx=np.ravel_multi_index((m+mm,n+nn),(2*mm+1,2*nn+1))
        q=np.sqrt(e-x[idx]**2-y[idx]**2+0j)
        return float((q*np.vdot(v,v)+abs(x[idx]*v[0]+y[idx]*v[1])**2/q).real/np.sin(g))
    output.incident=incident;output.flux=flux
    return sector,output
def estimate(A,details=False):
    LU=splu(A)
    rng=np.random.default_rng(1451)
    v=rng.normal(size=A.shape[0])+1j*rng.normal(size=A.shape[0]);v/=np.linalg.norm(v)
    history=[]
    for j in range(20):
        vin=v; a=LU.solve(vin);b=LU.solve(a,trans='H')
        history.append(np.linalg.norm(a))
        v=b/np.linalg.norm(b)
    out=dict(inverse_2norm_lower_bound=history[-1],history=history[-4:],
                inverse_singular_iteration_defect=float(np.linalg.norm(b-history[-1]**2*vin)/(history[-1]**2)),
                application_residual=float(np.linalg.norm(A@a-vin)))
    return (out,a/history[-1],vin) if details else out
def fft_pick(u,ny,m,n):
    wy=np.exp(-2j*np.pi*n*np.arange(ny)/ny)
    wx=np.exp(-2j*np.pi*m*np.arange(nx)/nx)
    cut=np.cumsum([nx*ny*p*p*(z+1)]*2)
    return np.concatenate([np.einsum('i,iajbl,j->abl',wx,w.reshape(nx,p,ny,p,l),wy,optimize=True).ravel()
                           for w,l in zip(np.split(u,cut),[z+1,z+1,z])])
def enc(x):
    return np.column_stack([x.real,x.imag]).tolist()
if __name__=='__main__':
    out={'volume_nm3':vol,'geometry_fraction':frac,'background_extra_loss':0.,'diagnostics':{}}
    for ny in (50,51,52,54):
        solver,port=ops(ny);data={}
        for m,n in [(-1,-46),(1,-46),(-1,-48),(-1,-45),(-1,-47),(7,-1),(-10,-2),(0,0)]:
            A=solver(m,n)
            data[f'{m},{n}']=estimate(A)
        out['diagnostics'][ny]=data
    out['actual_field_alignment']={}
    for ny,label in [(50,'p3_chunk07_degree'),(52,'p3_chunk07_y52')]:
        solver,port=ops(ny);data={}
        with np.load(D/(label+'.npz')) as f:u=f['u']; top=f['top'];bottom=f['bottom']
        for m,n in [(-1,-46),(1,-46),(7,-1),(-10,-2)]:
            A=solver(m,n)
            diag,right,left=estimate(A,True)
            us=fft_pick(u,ny,m,n)
            comp=right*np.vdot(right,us);source=A@us
            ix=np.ravel_multi_index((m+mm,n+nn),(2*mm+1,2*nn+1))
            entry=dict(estimate=diag,sector_align=float(np.linalg.norm(comp)/np.linalg.norm(us)),
                       source_align=float(abs(np.vdot(left,source))/np.linalg.norm(source)))
            for h,raw in enumerate((bottom,top)):
                v=port(us,m,n,h); vi=port(comp,m,n,h);orig=raw.reshape(2,-1)[:,ix]
                entry['bottom' if h==0 else 'top']=dict(project_check=float(np.linalg.norm(v-orig)/np.linalg.norm(orig)),
                    output_relative_unexplained=float(np.linalg.norm(v-vi)/np.linalg.norm(v)),
                    complex_total=enc(v),complex_dominant=enc(vi))
                assert np.linalg.norm(v-orig)<1e-13
            data[f'{m},{n}']=entry
        out['actual_field_alignment'][ny]=data
        del u
    (D/'bg07.json').write_text(json.dumps(out,indent=2))
