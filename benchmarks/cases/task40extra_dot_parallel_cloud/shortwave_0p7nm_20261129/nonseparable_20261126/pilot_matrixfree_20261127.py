import argparse, sys, time, json, resource, hashlib
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
import numpy as np
from scipy import sparse as sp, linalg as la
from scipy.linalg.blas import zgemv
from grouped_port_20261127 import make_port
from run_tensor_20261127 import run_tensor
from scipy.sparse.linalg import splu, spilu, gmres, LinearOperator
from scipy.interpolate import BarycentricInterpolator
from numpy.polynomial.legendre import leggauss,legvander,Legendre
import fem5_offangle_audit_refine as old
from shift_witness import mats
from fft_background_grouped_20261127 import make_inverse,quadratic,snap,trim
def K(a,b):return sp.kron(a,b,format='csr')
def mass_cut(p,nx,ny,nz,gorder,mode,xyphase=None):
    P=old.PER; H=2*old.HALF; widths=np.array([P/nx,P/ny,H/nz]); counts=np.array([nx,ny,nz]); shape=counts*p
    nodes=np.r_[-1.,Legendre.basis(p).deriv().roots(),1.]
    interp=BarycentricInterpolator(nodes,np.eye(p+1),axis=0,rng=0)
    g,w=leggauss(gorder); vol=0.; data=[[] for _ in range(3)]; rows=[[] for _ in range(3)]; cols=[[] for _ in range(3)]
    def bounds(z):
        t=z/H
        if mode=='flat': return np.array([[P/2-2.,P/2+2.],[P/2-2.,P/2+2.]])
        return np.array([[P/2-2.35+.7*t,P/2+2.3-.4*t],[P/2-2.05-.12*t,P/2+1.8+.64*t]])
    breaks=[]
    for d in range(2):
        b0,b1=bounds(0)[d],bounds(H)[d]
        for edge in np.arange(1,counts[d])*widths[d]:
            for l,r in zip(b0,b1):
                if (l-edge)*(r-edge)<0:breaks.append(H*(edge-l)/(r-l))
    for iz in range(nz):
      zs=sorted([iz*widths[2],(iz+1)*widths[2]]+[v for v in breaks if iz*widths[2]<v<(iz+1)*widths[2]])
      for ix in range(nx):
       for iy in range(ny):
        i=np.array([ix,iy,iz]);lo=i*widths
        for u,v in zip(zs,zs[1:]):
          zv=(u+v)/2+(v-u)*g/2
          b=np.array([bounds(z) for z in zv])
          aa=np.maximum(b[:,:,0],lo[:2]);bb=np.minimum(b[:,:,1],lo[:2]+widths[:2])
          if np.min(bb-aa)<=0:continue
          vv=np.sum(w*(bb[:,0]-aa[:,0])*(bb[:,1]-aa[:,1]))*(v-u)/2;vol+=vv
          xs=(aa+bb)[:,:,None]/2+(bb-aa)[:,:,None]*g[None,None,:]/2
          transverse=2*(xs-lo[:2][None,:,None])/widths[:2][None,:,None]-1
          zz=2*(zv-lo[2])/widths[2]-1
          weights=w[:,None,None]*w[None,:,None]*w[None,None,:]*((v-u)/8*np.prod(bb-aa,axis=1))[:,None,None]
          for c in range(3):
            f=[(legvander if j==c else lambda x,_:interp(x))(transverse[:,j,:],p-1) for j in range(2)]
            fz=legvander(zz,p-1) if c==2 else interp(zz)
            B=np.einsum('zia,zjb,zc->zijabc',*f,fz,optimize=True).reshape(gorder**3,-1)
            if xyphase is not None:
                phase=np.repeat(xyphase[c].ravel(),p+(c!=2)); B=B*phase
            local=B.conj().T@(weights.reshape(-1,1)*B)
            q=[(i[d]*p+np.arange(p+(d!=c))) for d in range(3)]
            q[0]%=shape[0];q[1]%=shape[1]
            size=(shape[0],shape[1],shape[2]+(c<2))
            ids=np.ravel_multi_index(np.meshgrid(*q,indexing='ij'),size).ravel()
            rows[c].extend(np.repeat(ids,len(ids)));cols[c].extend(np.tile(ids,len(ids)));data[c].extend(local.ravel())
    return sp.block_diag([sp.csr_matrix((data[c],(rows[c],cols[c])),shape=(int(np.prod(shape[:2])*(shape[2]+(c<2))),)*2) for c in range(3)],format='csr'),vol
def run(a):
    t=time.monotonic();p=a.p; nx=a.nx;ny=a.ny;nz=a.nz
    assert nx>=2 and ny>=2
    g=np.deg2rad(a.graze);f=np.deg2rad(a.phi);P=old.PER;H=2*old.HALF;k=2*np.pi/a.wavelength;si=old.SI
    if a.material == 'CXRO_5nm_bulk':
        if a.wavelength!=5: raise ValueError("Bulk index only pinned at 5 nm")
        si=complex(.9939685008571153,.004353934817528902)**2
    old.K0=k
    old.PX=(p,)*nx;old.PY=p;old.XWIDTH=[P/nx]*nx;old.YWIDTH=[P/ny]*ny
    old.KX=k*np.cos(g)*np.cos(f);old.KY=k*np.cos(g)*np.sin(f)
    span=int(np.ceil(2*P/a.wavelength))+1
    ids_ord=np.arange(-span,span+1,dtype=int)
    mx_ord,my_ord=np.meshgrid(ids_ord,ids_ord,indexing='ij')
    propagating=np.asarray((np.cos(g)*np.cos(f)+mx_ord*a.wavelength/P)**2+(np.cos(g)*np.sin(f)+my_ord*a.wavelength/P)**2<1)
    included=np.asarray((abs(mx_ord)<=a.mm)&(abs(my_ord)<=a.nn))
    omitted=int(np.count_nonzero(propagating & ~included))
    print(f"air propagating={np.count_nonzero(propagating)} omitted={omitted}",flush=True)
    if omitted: raise ValueError("air propagating mode inventory incomplete")
    nxy=nx*ny*p*p;nt=2*nxy; old.XE=old.XH=np.eye(nx*p)
    N=nxy*(3*nz*p+2)
    edges=[np.arange(nt)*(nz*p+1),np.arange(nt)*(nz*p+1)+nz*p]
    def ports(full=False):
        return [old.port(a.mm,a.nn,e,full) for e in (si,1.)]
    # Build modal projections only. Do not form the trace square on the iterative path.
    def lightport(e,quad,grouped=a.grouped):
        ms=np.arange(-a.mm,a.mm+1);ns=np.arange(-a.nn,a.nn+1)
        x=old.KX+ms*2*np.pi/P;y=old.KY+ns*2*np.pi/P
        X,Y=np.meshgrid(x/k,y/k,indexing='ij');X=X.ravel();Y=Y.ravel()
        if a.physical_bloch:
            from physical_bloch_basis_20261127 import projection
            hx,ex=projection(p,nx,P/nx,old.KX,x-old.KX,quad,a.carrier);hy,ey=projection(p,ny,P/ny,old.KY,y-old.KY,quad,a.carrier)
        else:
            hx,ex=old.fm(old.PX,old.XWIDTH,x-old.KX,1.,quad);hy,ey=old.fm(p,old.YWIDTH,y-old.KY,1.,quad)
        beta=np.sqrt(e-X*X-Y*Y+0j);assert min(abs(beta))>1e-7
        h1=beta+X*X/beta;h2=beta+Y*Y/beta;hv=X*Y/beta
        def adm(z):
            u,v=np.split(z,2)
            return np.r_[h1*u+hv*v,hv*u+h2*v]
        if grouped:
            tx=np.kron(ex[:,:p],hy[:,:p]);ty=np.kron(hx[:,:p],ey[:,:p])
            act,proj,adj,blocks,bytes_=make_port(tx,ty,np.repeat(ms,len(ns)),np.tile(ns,len(ms)),p,nx,ny,-1j*k*P*P,h1,h2,hv)
            return act,proj,adj,adm,beta,None,(X,Y),blocks,bytes_
        if a.verify_separable:
            mx,my=len(ms),len(ns);gx,gy=nx*p,ny*p
            def proj(z):
                u,v=z.reshape(2,gx,gy)
                return np.r_[(ex@u@hy.T).ravel(),(hx@v@ey.T).ravel()]
            def adj(z):
                u,v=z.reshape(2,mx,my)
                return np.r_[(ex.conj().T@u@hy.conj()).ravel(),(hx.conj().T@v@ey.conj()).ravel()]
            def act(z):return (-1j*k*P*P)*adj(adm(proj(z)))
            return act,proj,adj,adm,beta,None,(X,Y),None,sum(x.nbytes for x in (ex,hx,ey,hy))
        Fx=np.asfortranarray(np.kron(ex,hy));Fy=np.asfortranarray(np.kron(hx,ey))
        def proj(z):return np.r_[zgemv(1.,Fx,z[:nxy]),zgemv(1.,Fy,z[nxy:])]
        def adj(z):return np.r_[zgemv(1.,Fx,z[:len(X)],trans=2),zgemv(1.,Fy,z[len(X):],trans=2)]
        def adm(z):
            u,v=np.split(z,2)
            return np.r_[h1*u+hv*v,hv*u+h2*v]
        def action(z):return (-1j*k*P*P)*adj(adm(proj(z)))
        return action,proj,adj,adm,beta,(Fx,Fy),(X,Y),None,Fx.nbytes+Fy.nbytes
    trim();snap("volume")
    def verify_ports():
        rng=np.random.default_rng(701)
        v=np.load(a.trace_ref)['u'] if a.trace_ref else None
        results=[]
        for q in (23,35):
            for j,e in enumerate((si,1.)):
                D=lightport(e,q,False);G=lightport(e,q,True)
                ins=[rng.normal(size=nt)+1j*rng.normal(size=nt) for _ in range(4)]
                if v is not None: ins.append(v[edges[j]])
                yin=rng.normal(size=2*len(D[4]))+1j*rng.normal(size=2*len(D[4]))
                def discrepancy(u,w):return float(np.linalg.norm(u-w)/max(np.linalg.norm(w),1e-300))
                res=dict(q=q,face=j,actions=[discrepancy(G[0](x),D[0](x)) for x in ins],
                         projections=[discrepancy(G[1](x),D[1](x)) for x in ins],
                         adjoint=discrepancy(G[2](yin),D[2](yin)),reference_kind=('1D_tensor' if a.verify_separable else 'explicit_dense'),bytes_reference=D[-1],bytes_hypothetical_dense=16*nt*len(D[4]),bytes_grouped=G[-1],rss_mib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/1024)
                assert max(res['actions']+res['projections']+[res['adjoint']])<2e-11, res
                if a.bench_ports:
                    timings={}
                    for ii in range(3):
                        for mode,K in ((('ref',D),('grouped',G)) if ii%2==0 else (('grouped',G),('ref',D))):
                            t0=time.perf_counter()
                            for _ in range(8): test=K[0](ins[0])
                            timings.setdefault(mode,[]).append((time.perf_counter()-t0)/8)
                    res['hot_apply_median_sec']={k:float(np.median(v)) for k,v in timings.items()}
                results.append(res)
        return results
    if a.verify_ports:
        r=verify_ports()
        Path(a.out+'.json').write_text(json.dumps(r,indent=2))
        return
    if a.matrixfree or a.verify_volume:
        return run_tensor(a,old,mats,mass_cut,lightport,edges,N,k,si,P,H,g,f,t)
    mx,kx,lx,dx=old.cmats(old.PX,old.XWIDTH,old.KX);my,ky,ly,dy=old.cmats(p,old.YWIDTH,old.KY)
    mz,kz,lz,dz=mats(p,[H/nz]*nz)
    M1=K(lx,my);M2=K(mx,ly);M=sp.block_diag([M1,M2],format='csr')
    Mz=K(mx,my); G=sp.vstack([K(dx,my),K(mx,dy)],format='csr')
    C=-K(dx,dy.conj().T)
    Cxy=sp.bmat([[K(lx,ky),C],[C.getH(),K(kx,ly)]],format='csr')
    kt=K(Cxy-k*k*M,mz)+K(M,kz)
    bz=K(K(kx,my)+K(mx,ky)-k*k*Mz,lz)
    tz=-K(G,dz.T)
    air=sp.bmat([[kt,tz],[tz.getH(),bz]],format='csr')
    del kt,tz,bz,Cxy,C,G,M1,M2
    trim();snap("air")
    Q,v1=mass_cut(p,nx,ny,nz,2*p+3,a.geom)
    assert N==air.shape[0]
    vol=air-k*k*(si-1)*Q
    ps=[lightport(e,23) for e in (si,1.)]
    port_payload=[port[-1] for port in ps]
    def boundary_rhs(port):
        beta=port[4]; inc=np.zeros(2*len(beta),complex)
        z=np.ravel_multi_index((a.mm,a.nn),(2*a.mm+1,2*a.nn+1))
        inc[[z,z+len(beta)]]=np.sin(g)*np.array([np.cos(f),np.sin(f)])
        b=np.zeros(N,complex);b[edges[-1]]=2*(-1j*k*P*P)*port[2](port[3](inc))
        return b,inc
    rhs,inc=boundary_rhs(ps[-1])
    def operator(v,ps):
        def matvec(x):
            y=v(x) if callable(v) else v@x
            for j,idx in enumerate(edges): y[idx]+=ps[j][0](x[idx])
            return y
        return LinearOperator((N,N),matvec=matvec,dtype=complex)
    A=operator(vol,ps)
    def embed(idx,D):
        k0=sp.coo_matrix(D)
        return sp.csr_matrix((k0.data,(idx[k0.row],idx[k0.col])),shape=(N,N))
    def exact_sparse():
        D=vol
        for j,e in enumerate((si,1.)):
            D=D+embed(edges[j],old.port(a.mm,a.nn,e)[0])
        return D.tocsc()
    assembly=time.monotonic()-t; pts=[]; t0=time.monotonic()
    M0=sp.block_diag((K(M,mz),K(Mz,lz)),format='csr')
    inverse_check=None; smw_rank=0; coarse_dof=0
    if a.method=='fftBG':
        avg=v1/(P*P*H) if a.background is None else a.background
        cp=k*k*((si-1)*avg+1j*a.shift)
        pre,factor,inverse_check=make_inverse(air,M0,cp,ps,edges,nx,ny,p,nz,-1j*k*P*P,reorder=a.ordering,band=a.band)
        matrix_nnz=None
        ts=time.monotonic()
        B=LinearOperator((N,N),matvec=lambda x:A@pre(x),dtype=complex)
        v,info=gmres(B,rhs,rtol=2e-11,atol=0,restart=a.restart,maxiter=a.cycles,callback=pts.append,callback_type='pr_norm');u=pre(v)
    elif a.method=='direct':
        mat=exact_sparse(); fac=splu(mat,permc_spec=a.ordering or ('MMD_AT_PLUS_A' if a.method in ('direct','robinLU') else 'COLAMD'))
        factor=fac.nnz; matrix_nnz=mat.nnz; ts=time.monotonic()
        u=fac.solve(rhs);u+=fac.solve(rhs-A@u); info=0
    else:
        if a.method.startswith(('robin','port')):
            mat=vol
            for j,e in enumerate((si,1.)):
                mat=mat+embed(edges[j],(-1j*k*np.sqrt(e))*M)
            mat=mat.tocsc()
        else:mat=exact_sparse()
        if a.shift: mat=mat-1j*k*k*a.shift*sp.block_diag((K(M,mz),K(Mz,lz)),format='csc')
        if a.method in ('ras','sweep'):
            zcells=np.r_[np.tile(np.minimum(np.arange(nz*p+1)//p,nz-1),nt),np.tile(np.arange(nz*p)//p,nxy)]
            lim=np.linspace(0,nz,a.parts+1,dtype=int)
            facts=[]
            for l,r in zip(lim,lim[1:]):
                ix=np.flatnonzero((zcells>=l-a.overlap)&(zcells<r+a.overlap))
                own=(zcells[ix]>=l)&(zcells[ix]<r)
                sub=mat[ix,:][:,ix].tocsc()
                loc=splu(sub,permc_spec=a.ordering or 'COLAMD')
                facts.append((ix,own,loc))
            factor=sum(l.L.nnz+l.U.nnz for _,_,l in facts)
            def pre(x):
                z=np.zeros_like(x)
                if a.method=='ras':
                    for idx,own,f in facts: z[idx[own]]=f.solve(x[idx])[own]
                else:
                    for idx,own,f in facts+facts[-2::-1]:
                        rr=x-A@z
                        z[idx]+=f.solve(rr[idx])
                return z
            fac=None
        elif a.method=='robinLU':fac=splu(mat,permc_spec=a.ordering or ('MMD_AT_PLUS_A' if a.method in ('direct','robinLU') else 'COLAMD'))
        else:fac=spilu(mat,drop_tol=a.drop,fill_factor=a.fill,permc_spec=a.ordering or ('MMD_AT_PLUS_A' if a.method in ('direct','robinLU') else 'COLAMD'),diag_pivot_thresh=a.pivot)
        if fac is not None:
            factor=fac.L.nnz+fac.U.nnz
            pre=fac.solve
        coarse_dof=0
        if a.coarse:
            assert a.method in ('ras','sweep') and p>=2
            def extend(n,periodic,edge):
                if edge:
                    return sp.csr_matrix((np.ones(n),(p*np.arange(n),np.arange(n))),shape=(n*p,n))
                lp=np.r_[-1.,Legendre.basis(p).deriv().roots(),1.]
                r=[];c=[];q=[]
                for el in range(n):
                    for i,x in enumerate(lp[:-1]):
                        r.extend([el*p+i,el*p+i]);c.extend([el,(el+1)%n if periodic else el+1])
                        q.extend([(1-x)/2,(1+x)/2])
                if not periodic:r.append(n*p);c.append(n);q.append(1.)
                return sp.csr_matrix((q,(r,c)),shape=(n*p+(not periodic),n+(not periodic)))
            CP=sp.block_diag([K(K(extend(nx,True,c==0),extend(ny,True,c==1)),extend(nz,False,c==2)) for c in range(3)],format='csr')
            # Preserve an exact Galerkin coarse operator, never change the fine residual.
            PH=CP.getH().tocsr()
            cc=splu((PH@(mat@CP)).tocsc(),permc_spec='COLAMD')
            coarse_dof=CP.shape[1];factor+=cc.L.nnz+cc.U.nnz
            local_pre=pre
            def pre(x):
                z=CP@cc.solve(PH@x)
                z+=local_pre(x-A@z)
                return z
        matrix_nnz=mat.nnz
        smw_rank=0
        if a.method=='portILU':
            # Correct only the most grazing Fourier mode admittances in the PC.
            # Full fine operator uses all modes regardless of this selection.
            col=[]; rows=[]
            for j,e in enumerate((si,1.)):
                port=ps[j]; beta=port[4]; fx,fy=port[5]; X,Y=port[6]
                sel=np.argsort(abs(beta))[:a.ports]
                for q in sel:
                    V=np.zeros((2,N),complex)
                    V[0,edges[j][:nxy]]=fx[q]; V[1,edges[j][nxy:]]=fy[q]
                    b=beta[q];x=X[q]; y=Y[q]
                    D=np.array([[b+x*x/b-np.sqrt(e),x*y/b],[x*y/b,b+y*y/b-np.sqrt(e)]])
                    rows.append(V); col.append((-1j*k*P*P)*(V.conj().T@D))
            V=np.vstack(rows); U=np.hstack(col); W=fac.solve(np.asfortranarray(U))
            zlu=la.lu_factor(np.eye(V.shape[0])+V@W)
            smw_rank=V.shape[0]
            def pre(x):
                q=fac.solve(x)
                return q-W@la.lu_solve(zlu,V@q)
        ts=time.monotonic()
        # Right preconditioning; GMRES criterion measures the unpreconditioned residual.
        B=LinearOperator((N,N),matvec=lambda x:A@pre(x),dtype=complex)
        v,info=gmres(B,rhs,rtol=2e-11,atol=0,restart=a.restart,maxiter=a.cycles,callback=pts.append,callback_type='pr_norm');u=pre(v)
    solve=time.monotonic()-ts; setup=ts-t0
    if a.method=="fftBG": del B,pre
    elif a.method=="direct": del fac,mat
    resid=np.linalg.norm(A@u-rhs)/np.linalg.norm(rhs)
    trim();snap("solve:done")
    del A,ps
    if not a.ref: del air,M0
    trim();snap("audit:start")
    Q2,v2=mass_cut(p,nx,ny,nz,2*p+6,a.geom)
    dQ=Q2-Q
    matquad_rel=float(np.linalg.norm(dQ.data)/np.linalg.norm(Q2.data))
    del Q
    trim()
    auditports=[lightport(e,35) for e in (si,1.)]
    audit=operator(lambda x:vol@x-k*k*(si-1)*(dQ@x),auditports)
    rhs2,inc2=boundary_rhs(auditports[-1])
    vout=[port[1](u[idx]) for port,idx in zip(auditports,edges)];vout[1]-=inc2
    def total(v,port):
        return float(np.real(np.vdot(v,port[3](v)))/np.sin(g))
    T,R=[total(v,port) for v,port in zip(vout,auditports)]
    absorption=float(k*si.imag*np.real(np.vdot(u,Q2@u))/(P*P*np.sin(g)))
    independent=float(np.linalg.norm(audit@u-rhs2)/np.linalg.norm(rhs2))
    energy=float(1-R-T-absorption)
    report=dict(geometry=a.geom, method=a.method, shift=a.shift,pivot=a.pivot,ordering=a.ordering,drop=a.drop,fill=a.fill,p=p,nx=nx,ny=ny,nz=nz,graze=a.graze,ndof=N,vol_nnz=vol.nnz,solver_matrix_nnz=matrix_nnz,factor_entries=factor,coarse_dof=0 if a.method=='direct' else coarse_dof,correction_rank=0 if a.method=='direct' else smw_rank,info=int(info),iterations=len(pts),resid=float(resid),independent=independent,voxel_volume_error=abs(v1-v2),matquad_rel=matquad_rel,R=R,T=T,A=absorption,energy=energy,assembly_s=assembly,setup_s=setup,solve_s=solve,total_s=time.monotonic()-t,peak_mib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/1024)
    report['background_inverse_relative_error']=inverse_check
    report.update(port_grouped=a.grouped,port_projection_block_bytes=port_payload,wavelength_nm=a.wavelength,material=a.material,dimensions_nm=[P,P,H],air_propagating_orders=int(np.count_nonzero(propagating)),included_orders=(2*a.mm+1)*(2*a.nn+1),factor_storage_kind=('band_slots' if a.band else 'sparse_reported_entries'),phi=a.phi,mm=a.mm,nn=a.nn,contrast=[float((si-1).real),float((si-1).imag)])
    def audit_saved(saved,ref):
        x=np.load(saved)['u']; e=ref-x
        curl=(air+k*k*M0)@e
        mass=-k*k*(M0@e+(si-1)*(Q2@e))
        dtn=np.zeros_like(e)
        for i,idx in enumerate(edges): dtn[idx]=auditports[i][0](e[idx])
        U=np.array([curl,mass,dtn]); rhs_norm=np.linalg.norm(rhs2)
        ey=audit@e; closure=np.linalg.norm(U.sum(axis=0)-ey)/max(np.linalg.norm(ey),1e-300)
        err_res=np.linalg.norm(ey-(rhs2-audit@x)-(audit@ref-rhs2))/rhs_norm
        trace_mask=np.zeros(N,dtype=bool);trace_mask[np.concatenate(edges)]=True
        return dict(path=saved,coeff_relative=float(np.linalg.norm(e)/np.linalg.norm(ref)),electric_L2_relative=quadratic(e,M0)/quadratic(ref,M0),
                    curl_L2_relative=quadratic(e,air+k*k*M0)/quadratic(ref,air+k*k*M0),
                    true_relative_residual=float(np.linalg.norm(rhs2-audit@x)/rhs_norm),
                    term_norm_over_rhs=(np.linalg.norm(U,axis=1)/rhs_norm).tolist(),
                    term_real_gram_over_rhs_squared=(U.conj()@U.T/rhs_norm**2).real.tolist(),
                    summed_action_norm_over_rhs=float(np.linalg.norm(ey)/rhs_norm), closure_relative=float(closure),
                    error_residual_identity_gap_over_rhs=float(err_res),
                    trace_residual_share=float(np.linalg.norm((rhs2-audit@x)[trace_mask])**2/np.linalg.norm(rhs2-audit@x)**2))
    if a.ref:
        reference=np.load(a.ref)['u']; report['saved_ref_residual']=float(np.linalg.norm(audit@reference-rhs2)/np.linalg.norm(rhs2))
        assert report['saved_ref_residual']<1e-9
        report['saved_diagnostics']=[audit_saved(f,reference) for f in a.compare]
        report['field_match_electric_L2_relative']=quadratic(u-reference,M0)/quadratic(reference,M0)
    report['peak_mib']=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/1024
    np.savez(a.out+'.npz',u=u,bottom=vout[0],top=vout[1],history=pts)
    Path(a.out+'.json').write_text(json.dumps(report,indent=2));print(json.dumps(report),flush=True)
    assert not info and independent<1e-9 and abs(energy)<1e-7
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--p',type=int,default=2);p.add_argument('--nx',type=int,default=3);p.add_argument('--ny',type=int,default=3);p.add_argument('--nz',type=int,default=10);p.add_argument('--mm',type=int,default=5);p.add_argument('--nn',type=int,default=9);p.add_argument('--graze',type=float,default=3.);p.add_argument('--geom',choices=['taper','flat'],default='taper');p.add_argument('--method',choices=['direct','robinLU','robinILU','fullILU','portILU','ras','sweep','fftBG'],required=True);p.add_argument('--coarse',action='store_true');p.add_argument('--restart',type=int,default=55);p.add_argument('--cycles',type=int,default=5);p.add_argument('--parts',type=int,default=4);p.add_argument('--overlap',type=int,default=2);p.add_argument('--pivot',type=float,default=.01);p.add_argument('--shift',type=float,default=0.);p.add_argument('--ports',type=int,default=8);p.add_argument('--drop',type=float,default=1e-4);p.add_argument('--fill',type=float,default=5);p.add_argument('--ordering',choices=['COLAMD','MMD_AT_PLUS_A'],default=None);p.add_argument('--out',required=True)
    p.add_argument('--pc',choices=['band','axial','axial_local','axial_chunk'],default='band');p.add_argument('--wavelength',type=float,default=5.);p.add_argument('--material',choices=['frozen','CXRO_5nm_bulk'],default='frozen');p.add_argument('--matrixfree',action='store_true');p.add_argument('--verify-volume',action='store_true');p.add_argument('--grouped',action='store_true');p.add_argument('--verify-ports',action='store_true');p.add_argument('--verify-separable',action='store_true');p.add_argument('--bench-ports',action='store_true');p.add_argument('--trace-ref');p.add_argument('--band',action='store_true');p.add_argument('--phi',type=float,default=87.);p.add_argument('--background',type=float);p.add_argument('--ref');p.add_argument('--compare',nargs='*',default=[]);
    p.add_argument('--physical-bloch',action='store_true')
    p.add_argument('--carrier',type=float,default=0.)
    p.add_argument('--taper-y-offset-nm',type=float,default=0.)
    a=p.parse_args()
    if a.taper_y_offset_nm and not (a.matrixfree and not a.verify_volume and not a.verify_ports):
        p.error('The geometry offset requires the matrix-free solve')
    if not (0.<=a.carrier<=1.) or (a.carrier and not a.physical_bloch):
        p.error('Carrier must be in [0,1] and --physical-bloch must be enabled')
    if a.physical_bloch and not (a.matrixfree or a.verify_volume or a.verify_ports):
        p.error('The physical-cell Bloch basis is implemented for the matrix-free solver and audits')
    run(a)
