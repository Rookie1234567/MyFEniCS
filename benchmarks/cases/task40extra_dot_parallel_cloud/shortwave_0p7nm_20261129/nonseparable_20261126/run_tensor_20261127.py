import numpy as np,json,time,resource
from pathlib import Path
from scipy import sparse as sp
from scipy.sparse.linalg import gmres,LinearOperator
from tensor_volume_20261127 import Tensor,Cut,cut_plan,fft_inverse,snap,trim

def run_tensor(a,old,mats,mass_cut,lightport,edges,N,k,si,P,H,g,f,tstart):
    p,nx,ny,nz=a.p,a.nx,a.ny,a.nz
    z=nz*p; nxy=nx*ny*p*p
    assert a.grouped and a.band and a.method=='fftBG'
    xyphase=None
    if a.physical_bloch:
        from physical_bloch_basis_20261127 import forms,xy_cell_phases
        ax=forms(p,nx,P/nx,old.KX,a.carrier);ay=forms(p,ny,P/ny,old.KY,a.carrier)
        xyphase=xy_cell_phases(p,nx,ny,P,old.KX,old.KY,a.carrier)
    else:
        ax=old.cmats(old.PX,old.XWIDTH,old.KX); ay=old.cmats(p,old.YWIDTH,old.KY)
    az=mats(p,[H/nz]*nz)
    T=Tensor((ax,ay,az),[(nx*p,ny*p,z+1)]*2+[(nx*p,ny*p,z)])
    cut,v1=cut_plan(p,nx,ny,nz,P,H,a.geom,p+1,3*p+1,a.taper_y_offset_nm)
    Q=Cut(cut,T,xyphase);del cut; plan_bytes=Q.bytes
    ps=[lightport(e,23) for e in (si,1.)]
    snap('volume_plan')
    def rhs(ports):
        beta=ports[-1][4]; inc=np.zeros(2*len(beta),complex)
        ord0=np.ravel_multi_index((a.mm,a.nn),(2*a.mm+1,2*a.nn+1))
        inc[[ord0,ord0+len(beta)]]=np.sin(g)*np.array([np.cos(f),np.sin(f)])
        b=np.zeros(N,complex); b[edges[-1]]=2*(-1j*k*P*P)*ports[-1][2](ports[-1][3](inc))
        return b,inc
    b,inc=rhs(ps)
    def apply(u,cut,ports):
        y=T.apply(u,k*k)-k*k*(si-1)*cut(u)
        for i,ii in enumerate(edges):y[ii]+=ports[i][0](u[ii])
        return y
    if a.verify_volume:
        def K(a,b):return sp.kron(a,b,format='csr')
        def h(A):return A.conj().T
        mx,kx,lx,dx=ax;my,ky,ly,dy=ay;mz,kz,lz,dz=az
        M=sp.block_diag((K(lx,my),K(mx,ly)),format='csr')
        M0=sp.block_diag((K(M,mz),K(K(mx,my),lz)),format='csr')
        C=-K(dx,h(dy)); G=sp.vstack((K(dx,my),K(mx,dy)),format='csr')
        kt=K(sp.bmat([[K(lx,ky),C],[h(C),K(kx,ly)]],format='csr'),mz)+K(M,kz)
        tz=-K(G,dz.T); bz=K(K(kx,my)+K(mx,ky),lz)
        V=sp.bmat([[kt,tz],[h(tz),bz]],format='csr')
        R,_=mass_cut(p,nx,ny,nz,2*p+6,a.geom,xyphase)
        rng=np.random.default_rng(4133); tests=[rng.normal(size=N)+1j*rng.normal(size=N) for _ in range(4)]
        if a.trace_ref:tests.append(np.load(a.trace_ref)['u'])
        def rel(y,r):return float(np.linalg.norm(y-r)/np.linalg.norm(r))
        checks=[]
        for i in tests:
            curl,mass,dielectric=V@i,M0@i,R@i
            total=curl-k*k*(mass+(si-1)*dielectric)
            for j,ids in enumerate(edges):total[ids]+=ps[j][0](i[ids])
            checks.append(dict(curl=rel(T.apply(i),curl),mass=rel(T.apply(i,part='mass'),mass),
                               dielectric=rel(Q(i),dielectric),full=rel(apply(i,Q,ps),total)))
        assert max(max(c.values()) for c in checks)<2e-10, checks
        x=tests[0];dur={}
        for label,fn in [('structured',lambda x:apply(x,Q,ps)),('sparse_body',lambda x:V@x-k*k*(M0@x+(si-1)*(R@x)))]:
            s=time.perf_counter()
            for _ in range(8):fn(x)
            dur[label]=(time.perf_counter()-s)/8
        Path(a.out+'.json').write_text(json.dumps(dict(checks=checks,dt_s=dur),indent=2))
        return
    def kval():return k*k*(1+(si-1)*(v1/(P*P*H) if a.background is None else a.background)+1j*a.shift)
    t0=time.monotonic()
    pc_meta={}
    pre,factor_bytes,check=fft_inverse(T,ps,nx,ny,nz,p,kval(),pc=a.pc,diagnostics=pc_meta,localz=mats(p,[H/nz]) if a.pc in {"axial_local","axial_chunk"} else None,orders=(a.mm,a.nn));trim();snap('matrixfree_pc_done')
    ts=time.monotonic(); pts=[]
    A=lambda u:apply(u,Q,ps)
    B=LinearOperator((N,N),matvec=lambda x:A(pre(x)),dtype=complex)
    q,info=gmres(B,b,rtol=2e-11,atol=0,restart=a.restart,maxiter=a.cycles,callback=pts.append,callback_type='pr_norm')
    u=pre(q); del q,B,pre
    solve=time.monotonic()-ts
    internal=np.linalg.norm(A(u)-b)/np.linalg.norm(b)
    del A,Q,ps
    trim();snap('audit_start')
    cut2,v2=cut_plan(p,nx,ny,nz,P,H,a.geom,p+3,3*p+4,a.taper_y_offset_nm)
    Q2=Cut(cut2,T,xyphase);del cut2
    aud=[lightport(e,35) for e in (si,1.)]
    b2,inc2=rhs(aud)
    ar=np.linalg.norm(apply(u,Q2,aud)-b2)/np.linalg.norm(b2)
    out=[port[1](u[idx]) for port,idx in zip(aud,edges)];out[1]-=inc2
    trans,refl=[float(np.real(np.vdot(y,port[3](y)))/np.sin(g)) for y,port in zip(out,aud)]
    absb=float(k*si.imag*np.vdot(u,Q2(u)).real/(P*P*np.sin(g)))
    d=dict(physical_bloch=bool(a.physical_bloch),carrier=(a.carrier if a.physical_bloch else 1.),taper_y_offset_nm=a.taper_y_offset_nm,cut_volume_nm3=float(v1),background_k2=[float(kval().real),float(kval().imag)],wavelength_nm=a.wavelength,p=p,nx=nx,ny=ny,nz=nz,graze=a.graze,phi=a.phi,material=a.material,ndof=N,
           included_orders=(2*a.mm+1)*(2*a.nn+1),iterations=len(pts),info=int(info),resid=float(internal),independent=float(ar),
           R=refl,T=trans,A=absb,energy=1-refl-trans-absb,assembly_s=t0-tstart,setup_s=ts-t0,solve_s=solve,total_s=time.monotonic()-tstart,
           peak_mib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/1024,
           cut_plan_bytes=plan_bytes,cut_audit_plan_bytes=Q2.bytes,background_factor_payload_bytes=factor_bytes,
           pc_reference_error=check,cut_volume_difference=abs(v1-v2),restart=a.restart,**pc_meta)
    if a.trace_ref:
        back=np.load(a.trace_ref); rat=lambda u,v:float(np.linalg.norm(u-v)/np.linalg.norm(v))
        d['saved_comparison']=dict(u=rat(u,back['u']),top=rat(out[1],back['top']),bottom=rat(out[0],back['bottom']))
    Path(a.out+'.json').write_text(json.dumps(d,indent=2)); print(json.dumps(d),flush=True)
    np.savez(a.out+'.npz',u=u,bottom=out[0],top=out[1],history=pts)
    assert not info and ar<1e-9 and abs(d['energy'])<1e-7
