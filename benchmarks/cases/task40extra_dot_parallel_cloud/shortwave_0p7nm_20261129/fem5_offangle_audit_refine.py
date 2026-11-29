#!/usr/bin/env python3
"""Two physical slabs, p(2,3,pz) Nedelec, mirror projected, condensed and recovered."""
import argparse,json,time,resource
import numpy as np
from scipy.sparse.linalg import LinearOperator, gmres, splu
from scipy import sparse as sp,linalg as la
from scipy.interpolate import BarycentricInterpolator
from numpy.polynomial.legendre import Legendre,leggauss,legvander
from shift_witness import mats
from audit5_axial_anisotropic import audit
from parity import PER,HALF,WX,check
from parity import K0,SI
WL=5.
GRAZE=np.cos(np.deg2rad(88)); KY=K0*np.sin(np.deg2rad(88))
XWIDTH=[(PER-WX)/2,WX,(PER-WX)/2]
from parity import YLOW,YUP
YFACE=(0.,YLOW[0],YUP[0],YUP[1],YLOW[1],PER)
YCOUNT=(1,1,1,1,1)
PY=6
NZ=2
LOW=range(1,4); UP=range(2,3)
YWIDTH=[(v-u)/n for u,v,n in zip(YFACE,YFACE[1:],YCOUNT) for _ in range(n)]
assert np.max(abs(np.r_[0.,np.cumsum(YWIDTH)][[1,2,3,4]]-np.array([YLOW[0],YUP[0],YUP[1],YLOW[1]])))<1e-13
PHASE=np.exp(1j*PER*KY)
CAP=3.7037037037037037

def xmirror(kind,par,px):
    assert px[0]==px[2]
    start=np.r_[0,np.cumsum(px)]
    nn=int(start[-1])
    rows=[];cols=[];values=[];seen=set();k=0
    for i in range(nn):
        if i in seen:continue
        if kind=='h':
            j=(-i)%nn;sign=1
        else:
            slab=np.searchsorted(start,i,side='right')-1
            loc=i-start[slab]
            j=start[2-slab]+loc
            sign=(-1)**int(loc)
        seen.update((i,j))
        if i==j and sign!=par:continue
        if i==j:
            rows.append(i);cols.append(k);values.append(1.)
        else:
            rows.extend((i,j));cols.extend((k,k));values.extend((2**-.5,par*sign*2**-.5))
        k+=1
    return sp.coo_matrix((values,(rows,cols)),shape=(nn,k)).toarray()

PAT=SI; SCALE=1.; PX=(2,2,2); XE=np.eye(6); XH=np.eye(6)
KX=0.; PHASEX=1+0j; POL=(-1.,0.); PHI=90.; ALPHA=2.

def cmats(p,widths,k,selected=None):
    degrees=np.broadcast_to(p,(len(widths),)); off=np.r_[0,np.cumsum(degrees)]
    n=off[-1]
    M=np.zeros((n,n),complex);K=M.copy();L=M.copy();D=M.copy()
    for j,a in enumerate(widths):
        if selected is not None and j not in selected:continue
        p=int(degrees[j]); x,w=leggauss(p+3)
        nodes=np.r_[-1.,Legendre.basis(p).deriv().roots(),1.]
        q=BarycentricInterpolator(nodes,np.eye(p+1),axis=0,rng=0)
        h,dh=q(x),q.derivative(x)
        ef=legvander(x,p-1)
        ix=np.arange(off[j],off[j+1]+1)%n; ix2=ix[:-1]
        d=dh*(2/a)+1j*k*h
        W=w*a/2
        M[np.ix_(ix,ix)]+=h.T@(W[:,None]*h)
        K[np.ix_(ix,ix)]+=d.conj().T@(W[:,None]*d)
        D[np.ix_(ix2,ix)]+=ef.T@(W[:,None]*d)
        L[np.ix_(ix2,ix2)]+=ef.T@(W[:,None]*ef)
    return M,K,L,D

def lateral(yrange):
    mx,kx,lx,dx=cmats(PX,XWIDTH,KX)
    mx1,_,lx1,_=cmats(PX,XWIDTH,KX,selected=[1])
    my,ky,ly,dy=cmats(PY,YWIDTH,KY); my1,_,ly1,_=cmats(PY,YWIDTH,KY,selected=yrange)
    px=lambda a: XH.T@a@XH
    ex=lambda a: XE.T@a@XE
    g=XE.T@dx@XH
    mx,kx,lx,mx1,lx1=px(mx),px(kx),ex(lx),px(mx1),ex(lx1)
    kr=np.kron; h=lambda x:x.conj().T
    M1=kr(lx,my);M2=kr(mx,ly);M=la.block_diag(M1,M2)
    et=la.block_diag(kr(lx1,my1),kr(mx1,ly1))
    ez=kr(mx1,my1)
    cross=-kr(g,h(dy))
    K=np.block([[kr(lx,ky)-K0*K0*M1,cross],[h(cross),kr(kx,ly)-K0*K0*M2]])-K0*K0*(PAT-1)*et
    G=np.vstack((kr(g,my),kr(mx,dy))); N=kr(kx,my)+kr(mx,ky)-K0*K0*(kr(mx,my)+(PAT-1)*ez)
    return K,M,G,N,et,ez

def fm(p,width,ks,phase,q=24):
    g,w=leggauss(q)
    degrees=np.broadcast_to(p,(len(width),)); off=np.r_[0,np.cumsum(degrees)]
    n=off[-1]; H=np.zeros((len(ks),n+1),complex);E=np.zeros((len(ks),n),complex)
    s=0.
    for j,l in enumerate(width):
        p=int(degrees[j])
        nodes=np.r_[-1.,Legendre.basis(p).deriv().roots(),1.]
        hf=BarycentricInterpolator(nodes,np.eye(p+1),axis=0,rng=0)(g); ef=legvander(g,p-1)
        x=s+l/2*(g+1)-PER/2;v=slice(off[j],off[j+1]+1)
        W=np.exp(-1j*ks[:,None]*x)*(w*l/2/PER)
        H[:,v]+=W@hf;E[:,off[j]:off[j+1]]+=W@ef
        s+=l
    H[:,0]+=phase*H[:,-1]
    return H[:,:-1],E

def port(mm,nn,e,full=False):
    ms=np.arange(-mm,mm+1);ns=np.arange(-nn,nn+1)
    x=KX+ms*2*np.pi/PER;y=KY+ns*2*np.pi/PER
    X,Y=np.meshgrid(x/K0,y/K0,indexing='ij');X=X.ravel();Y=Y.ravel()
    q=36 if full else 24
    hx,ex=fm(PX,XWIDTH,x-KX,1.,q);hy,ey=fm(PY,YWIDTH,y-KY,1.,q)
    Fx=np.kron(ex if full else ex@XE,hy);Fy=np.kron(hx if full else hx@XH,ey)
    F=la.block_diag(Fx,Fy)
    b=np.sqrt(e-X*X-Y*Y+0j)
    if np.min(abs(b))<1e-7:raise ValueError('grazing boundary mode')
    A11=b+X**2/b;A22=b+Y**2/b;A12=X*Y/b
    L=len(X)
    def adm(u):
        return np.concatenate((A11[:,None]*u[:L]+A12[:,None]*u[L:],A12[:,None]*u[:L]+A22[:,None]*u[L:]),axis=0)
    T=-1j*K0*PER**2*(F.conj().T@adm(F))
    return T,F,adm,b,[(int(i),int(j)) for i in ms for j in ns]

def axial(p):
    g,w=leggauss(p+2); e=legvander(g,p-1)
    nodes=np.r_[-1.,Legendre.basis(p).deriv().roots(),1.]
    q=BarycentricInterpolator(nodes,np.eye(p+1),axis=0,rng=0)
    tv=q(g);td=q.derivative(g)
    M,K,L,D=mats(p,[HALF/NZ]*NZ)
    z=np.concatenate([j*HALF/NZ+HALF/(2*NZ)*(nodes[:-1]+1) for j in range(NZ)]+[[HALF]])
    lift=np.stack((1-z/HALF,z/HALF),axis=1)
    laa,ev=la.eigh(K[1:-1,1:-1],M[1:-1,1:-1],check_finite=True)
    assert np.linalg.norm(lift.T@K[:,1:-1])<2e-11
    C=(lift.T@M[:,1:-1])@ev
    return M,K,L,D,laa,ev,C,lift,(w,e,tv,td)

def slab(p,yrange,recovery_only=False):
    Mz,Kz,Lz,Dz,lam,V,C,lift,quad=axial(p)
    K,M,G,N,et,ez=lateral(yrange)
    nf=la.lu_factor(N,check_finite=False)
    nq=len(K)
    Ksp,Msp,Gsp,Nsp=map(sp.csc_matrix,(K,M,G,N))
    def sparse_shift(l):
        B=np.sqrt(l)*Gsp
        return splu(sp.bmat([[Ksp+l*Msp,B],[B.getH(),Nsp]],format='csc'),permc_spec='MMD_AT_PLUS_A',diag_pivot_thresh=0.1)
    def recover(t0,t1):
        ep0,ep1=K@t0,K@t1
        w=[]
        for i,l in enumerate(lam):
            rhs=-(C[0,i]*ep0+C[1,i]*ep1)
            B=np.sqrt(l)*Gsp; Bh=B.getH(); T=Ksp+l*Msp
            lu=splu(sp.bmat([[T,B],[Bh,Nsp]],format='csc'),permc_spec='MMD_AT_PLUS_A',diag_pivot_thresh=0.1)
            rhs_mixed=np.r_[rhs,np.zeros(N.shape[0],dtype=complex)]
            x=lu.solve(rhs_mixed)
            r=rhs_mixed-np.r_[T@x[:nq]+B@x[nq:], Bh@x[:nq]+Nsp@x[nq:]]
            x+=lu.solve(r)
            w.append(x[:nq].copy())
        U=np.outer(t0,lift[:,0])+np.outer(t1,lift[:,1]); U[:,1:-1]+=np.column_stack(w)@V.T
        # derivative of a conforming H1 z polynomial is exactly representable in L2 z.
        LiD=la.solve(Lz,Dz,assume_a='pos')
        Ezz=la.lu_solve(nf,Gsp.getH()@(U@LiD.T),check_finite=False)
        # Fixed correction using the original mixed equations, not the eliminated identity.
        Zr=((G.conj().T.astype(np.clongdouble)@U.astype(np.clongdouble))@Dz.T.astype(np.longdouble)
            - (N.astype(np.clongdouble)@Ezz.astype(np.clongdouble))@Lz.T.astype(np.longdouble))
        correction=la.lu_solve(nf,Zr.astype(complex),check_finite=False)
        Ezz+=la.solve(Lz,correction.T,assume_a='pos').T
        r_t=K@U@Mz.T+M@U@Kz.T-(G@Ezz)@Dz
        r_n=(N.astype(np.clongdouble)@Ezz.astype(np.clongdouble))@Lz.T.astype(np.longdouble)                -(G.conj().T.astype(np.clongdouble)@U.astype(np.clongdouble))@Dz.T.astype(np.longdouble)
        den_t=(abs(K)@abs(U)@abs(Mz.T)+abs(M)@abs(U)@abs(Kz.T)+abs(G)@abs(Ezz)@abs(Dz))
        den_n=(abs(N)@abs(Ezz)@abs(Lz.T)+abs(G.conj().T)@abs(U)@abs(Dz.T))
        tnorm=float(np.max(abs(r_t[:,1:-1])/np.maximum(1e-300,den_t[:,1:-1])))
        nnorm=float(np.max(abs(r_n)/np.maximum(1e-300,den_n)))
        w,e,tv,td=quad
        a=0.
        for j in range(NZ):
            rr=U[:,j*p:j*p+p+1]@tv.T; zz=Ezz[:,j*p:j*p+p]@e.T
            a+=float(np.real(np.einsum('ij,ij,j->',rr.conj(),et@rr,w)+np.einsum('ij,ij,j->',zz.conj(),ez@zz,w))*HALF/(2*NZ))
        return r_t[:,0],r_t[:,-1],den_t[:,0],den_t[:,-1],tnorm,nnorm,a,U,Ezz
    if recovery_only:
        return recover
    Ce=M-G@la.lu_solve(nf,G.conj().T,check_finite=False)
    del nf,et,ez
    # Axially reflected homogeneous slab has identical left/right diagonal trace blocks.
    # Check the generalized eigenvector end projections and lift matrices before aliasing.
    dz=np.max(abs(C[0]**2-C[1]**2))/np.max(abs(C)**2)
    Zm=lift.T@Mz@lift; Zk=lift.T@Kz@lift
    rz=max(abs(Zm[0,0]-Zm[1,1])/np.max(abs(Zm)),abs(Zk[0,0]-Zk[1,1])/np.max(abs(Zk)))
    assert max(dz,rz)<1e-11,(dz,rz)
    print(json.dumps(dict(slab_symmetry_end_weight_error=float(dz),slab_symmetry_lift_error=float(rz))),flush=True)
    S=[np.zeros_like(K) for _ in range(2)]
    nq=len(K); test=np.array([0,nq//4,nq//2,nq-1])
    e=np.zeros((nq,len(test)),dtype=complex,order='F')
    e[test,np.arange(len(test))]=1
    panel_width=192
    start=time.monotonic()
    def lifted_solve(lu, v):
        rhs=np.zeros((nq+N.shape[0],v.shape[1]),dtype=complex,order='F')
        rhs[:nq]=v
        return lu.solve(rhs)[:nq]
    for i,val in enumerate(lam):
        lu=sparse_shift(val)
        witness=lifted_solve(lu,e)
        # Refine witnessed columns using the same condensed operator in small panels.
        for _ in range(2):
            res=np.empty_like(e)
            for row in range(0,nq,panel_width):
                part=slice(row,min(row+panel_width,nq))
                res[part]=e[part]-(K[part]+val*Ce[part])@witness
            witness+=lifted_solve(lu,res)
        del res
        q=0.
        for row in range(0,nq,panel_width):
            part=slice(row,min(row+panel_width,nq))
            A=K[part]+val*Ce[part]
            r=e[part]-A@witness
            den=abs(A)@abs(witness)+abs(e[part])
            q=max(q,float(np.max(abs(r)/np.maximum(den,1e-300))))
        if q>1e-10:raise RuntimeError(('condensed unit column fail',i,q))
        del A, witness
        weights=[C[0,i]**2,C[0,i]*C[1,i]]
        for col in range(0,nq,panel_width):
            width=min(panel_width,nq-col); cols=slice(col,col+width)
            b=np.zeros((nq,width),dtype=complex,order='F')
            b[col+np.arange(width),np.arange(width)]=1
            invp=lifted_solve(lu,b)
            for j,v in enumerate(weights):S[j][:,cols]+=v*invp
            del b,invp
        del lu
        if i==2:
            estimate=(time.monotonic()-start)*len(lam)/3
            print('slab projected factor and panel sec',estimate,flush=True)
            if estimate>29:raise RuntimeError('wall forecast')
    Zm=lift.T@Mz@lift; Zk=lift.T@Kz@lift
    Kl=Ksp.tocsr(); Kr=Ksp.T.tocsr()  # Use transpose, not adjoint: product is K S K.
    for l,(i,j) in enumerate(((0,0),(0,1))):
        KS=Kl@S[l]
        for row in range(0,nq,panel_width):
            part=slice(row,min(row+panel_width,nq))
            S[l][part]=Zm[i,j]*K[part]+Zk[i,j]*Ce[part]-(Kr@KS[part].T).T
        del KS
    return [S[0],S[1],S[0]]

def mark(phase):
    check(phase)
    print(json.dumps(dict(marker=phase,peak_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)),flush=True)

def main(p,mm,nn,out,method,port_order):
    start=time.monotonic();check('before_lower')
    if port_order=='early':
        b0,F0,adm0,be0,ids=port(mm,nn,1)
        bs,Fs,adms,bes,_=port(mm,nn,SI)
    Sl=slab(p,LOW);mark('after_lower')
    Su=slab(p,UP);mark('after_upper')
    if port_order=='late':
        b0,F0,adm0,be0,ids=port(mm,nn,1)
        bs,Fs,adms,bes,_=port(mm,nn,SI)
    mark('ports_and_slabs_ready')
    n=len(b0)
    inc=np.zeros(2*len(ids),complex)
    idx=ids.index((0,0)); inc[[idx,idx+len(ids)]]=np.array(POL)*np.exp(1j*K0*GRAZE*CAP)
    rhs=2*(-1j*K0*PER**2)*(F0.conj().T@adm0(inc[:,None])).ravel()
    # Eliminate the two outside planes one at a time, avoid a dense (3n)^2 copy.
    mark('before_endpoint_lu')
    trace_start=time.monotonic(); slab_and_port_setup=trace_start-start
    def make_endpoint(sl, index, boundary):
        target=np.empty(boundary.shape,dtype=np.complex128,order='F')
        np.add(sl[index],boundary,out=target)
        sl[index]=None
        lu=la.lu_factor(target,overwrite_a=True,check_finite=False)
        assert np.shares_memory(lu[0],target)
        return lu
    FL=make_endpoint(Sl,0,bs)
    FU=make_endpoint(Su,2,b0)
    mark('after_endpoint_lu')
    crhs=-Su[1]@la.lu_solve(FU,rhs,check_finite=False)
    history=[]; true_central_rel=None; solver_setup_time=None; solver_iter_time=None
    if method in ('direct','inplace'):
        if method=='inplace':
            mid=np.empty(Sl[2].shape,dtype=np.complex128,order='F')
            np.add(Sl[2],Su[0],out=mid)
        else:
            mid=Sl[2]+Su[0]
        for blocks,factor in ((Sl,FL),(Su,FU)):
            off=blocks[1]
            for start_col in range(0,n,96):
                cols=slice(start_col,min(start_col+96,n))
                mid[:,cols]-=off@la.lu_solve(factor,off[:,cols],check_finite=False)
        mark('before_central_solve')
        t_iter=time.monotonic(); solver_setup_time=t_iter-trace_start
        if method=='inplace':
            mid_lu=la.lu_factor(mid,overwrite_a=True,check_finite=False)
            assert np.shares_memory(mid_lu[0],mid)
            t1=la.lu_solve(mid_lu,crhs,check_finite=False)
            if method!='inplace': del mid_lu
        else:
            t1=la.solve(mid,crhs,check_finite=False)
        solver_iter_time=time.monotonic()-t_iter
        del mid, off, blocks, factor
    else:
        def action(x):
            return Sl[2]@x+Su[0]@x-Sl[1]@la.lu_solve(FL,Sl[1]@x,check_finite=False)-Su[1]@la.lu_solve(FU,Su[1]@x,check_finite=False)
        op=LinearOperator((n,n),matvec=action,dtype=np.complex128)
        if method=='gmres_midlu':
            fm=la.lu_factor(np.asfortranarray(Sl[2]+Su[0]),overwrite_a=True,check_finite=False)
            pre=LinearOperator((n,n),matvec=lambda x:la.lu_solve(fm,x,check_finite=False),dtype=np.complex128)
        else:
            diag=Sl[2].diagonal()+Su[0].diagonal()
            assert np.min(abs(diag))>0
            pre=LinearOperator((n,n),matvec=lambda x:x/diag,dtype=np.complex128)
        mark('before_central_solve')
        t_iter=time.monotonic(); solver_setup_time=t_iter-trace_start
        t1,info=gmres(op,crhs,x0=np.zeros(n,complex),rtol=2e-13,atol=0,M=pre,restart=70,maxiter=12,callback=history.append,callback_type='pr_norm')
        solver_iter_time=time.monotonic()-t_iter
        rel=float(np.linalg.norm(action(t1)-crhs)/np.linalg.norm(crhs)); true_central_rel=rel
        print(json.dumps(dict(gmres_info=int(info),iterations=len(history),true_central_rel=rel)),flush=True)
        if info or rel>3e-13: raise RuntimeError('central GMRES did not pass original residual')
    if method=='gmres_midlu': del fm,pre,op
    t0=la.lu_solve(FL,-Sl[1]@t1,check_finite=False)
    t2=la.lu_solve(FU,rhs-Su[1]@t1,check_finite=False)
    assert method=='inplace'
    trace_wall=time.monotonic()-trace_start
    mark('after_endpoint_elimination')
    history_refine=[]
    for refine in range(3):
        rec=slab(p,LOW,recovery_only=True)
        l0,l1,d0,d1,li,lz,lossl,UL,ZL=rec(t0,t1)
        del rec
        mark('after_lower_recovery')
        rec=slab(p,UP,recovery_only=True)
        u0,u1,e0,e1,ui,uz,lossu,UU,ZU=rec(t1,t2)
        del rec
        mark('after_upper_recovery')
        edge=lambda r,d:float(np.max(abs(r)/np.maximum(1e-300,d)))
        rr=[edge(l0+bs@t0,d0+abs(bs)@abs(t0)), edge(l1+u0,d1+e0),edge(u1+b0@t2-rhs,e1+abs(b0)@abs(t2)+abs(rhs))]
        residual=[li,lz,ui,uz]+rr
        assert max(residual)<1e-10, residual
        # Complex signed tangential fields at the exterior physical planes.
        top=(F0@t2-inc)*np.tile(np.exp(1j*K0*be0*CAP),2)
        bottom=(Fs@t0)*np.tile(np.exp(1j*K0*bes*CAP),2)
        flow=lambda v,adm:float(np.real(np.vdot(v,adm(v[:,None]).ravel()))/GRAZE)
        R=flow(top,adm0);T=flow(bottom,adms); Acap=flow(Fs@t0,adms)-T
        Ag=K0*PAT.imag*np.array([lossl,lossu])/(PER**2*GRAZE)
        energy=1-R-T-Acap-sum(Ag)
        assert abs(energy)<2e-10, energy
        mark('before_independent_audit')
        b0q,F0q,adm0q,_,_=port(mm,nn,1,True)
        bsq,_,_,_,_=port(mm,nn,SI,True)
        xf=la.block_diag(np.kron(XE,np.eye(PY*len(YWIDTH))),np.kron(XH,np.eye(PY*len(YWIDTH))))
        rhsq=2*(-1j*K0*PER**2)*(F0q.conj().T@adm0q(inc[:,None])).ravel()
        audit_rows=[];audit_abs=[]
        worst_res=None
        for q in (2,0):
            lr,ld,li,al=audit(UL,ZL,p,XWIDTH,YWIDTH,HALF,K0,PAT,LOW,1.,XE,XH,q,phasex=1.,k_cov=(KX,KY,0.),px_order=PX,py_order=PY,nz_cells=NZ)
            ur,ud,ui,au=audit(UU,ZU,p,XWIDTH,YWIDTH,HALF,K0,PAT,UP,1.,XE,XH,q,phasex=1.,k_cov=(KX,KY,0.),px_order=PX,py_order=PY,nz_cells=NZ)
            qt0=xf@t0;qt2=xf@t2
            rows=li+ui+[edge(lr[0]+bsq@qt0,ld[0]+abs(bsq)@abs(qt0)),
                edge(lr[1]+ur[0],ld[1]+ud[0]),edge(ur[1]+b0q@qt2-rhsq,ud[1]+abs(b0q)@abs(qt2)+abs(rhsq))]
            mutant=edge(lr[1],ld[1]+ud[0])
            print('independent per-cell all original rows:',q,rows,'omitted interface mutant',mutant,flush=True)
            assert mutant>1e-7
            if worst_res is None:
                worst_res=(xf.T@(lr[0]+bsq@qt0),xf.T@(lr[1]+ur[0]),xf.T@(ur[1]+b0q@qt2-rhsq))
            alose=K0*np.array([al,au])/(PER**2*GRAZE)
            assert np.max(abs(alose-Ag))<1e-11
            audit_rows.append(rows);audit_abs.append(alose.tolist())
        history_refine.append(audit_rows)
        metric=max(max(z) for z in audit_rows)
        if metric<1e-10:break
        if refine==2:
            raise AssertionError(("original-row goal not met",history_refine))
        fL,fM,fU=worst_res
        dtL=la.lu_solve(FL,-fL,check_finite=False)
        dtU=la.lu_solve(FU,-fU,check_finite=False)
        dtM=la.lu_solve(mid_lu,-fM-Sl[1]@dtL-Su[1]@dtU,check_finite=False)
        t0+=dtL-la.lu_solve(FL,Sl[1]@dtM,check_finite=False)
        t2+=dtU-la.lu_solve(FU,Su[1]@dtM,check_finite=False)
        t1+=dtM
        print("independent trace refinement",refine,metric,[float(np.linalg.norm(x)) for x in (fL,fM,fU)],flush=True)
    del mid_lu,FL,FU,Sl,Su
    np.savez(out+'.fields.npz', UL=UL,ZL=ZL,UU=UU,ZU=ZU,top=top,bottom=bottom,interface=Fs@t0,be0=be0,bes=bes,ids=ids,polarization=POL)
    mark('done')
    def tx(v):
        return [[(float(c.real),float(c.imag)) for c in row] for row in np.stack(np.split(v,2),axis=1)]
    o=dict(shared_symmetric_trace_diagonals=True,z_cells_per_slab=NZ,py=PY,full_uniform_tensor_p6=(p==6 and PY==6 and all(q==6 for q in PX)),wavelength_nm=WL,material_eps=[SI.real,SI.imag],contrast=SCALE,px=PX, ywidth=YWIDTH, method=method,port_order=port_order,trace_wall=trace_wall,slab_and_port_setup=slab_and_port_setup,solver_setup_time=solver_setup_time,solver_iter_time=solver_iter_time,true_central_rel=true_central_rel,iterations=len(history),gmres_history=[float(x) for x in history],p=p,phi=PHI,graze=ALPHA,mm=mm,nn=nn,nt=n,ids=ids,top=tx(top),bottom=tx(bottom),R=R,T=T,A_cap=Acap,A_layers=Ag.tolist(),energy=energy,
           audit_refinement_history=history_refine,original_tensor_residuals=residual,independent_cell_residuals=audit_rows,independent_absorption=audit_abs,wall=time.monotonic()-start,peak_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
    with open(out,'w') as f:json.dump(o,f,allow_nan=False)
    print({k:v for k,v in o.items() if k not in ('ids','top','bottom')},flush=True)

if __name__=='__main__':
    ap=argparse.ArgumentParser();ap.add_argument('p',type=int);ap.add_argument('m',type=int);ap.add_argument('n',type=int);ap.add_argument('out'); ap.add_argument('--phi',type=float,required=True)
    ap.add_argument('--graze',type=float,default=2.)
    ap.add_argument('--method',choices=['direct','inplace','gmres','gmres_midlu'],required=True)
    ap.add_argument('--port-order',choices=['early','late'],default='early')
    ap.add_argument('--pol',choices=('s','p'),required=True)
    ap.add_argument('--px',nargs=3,type=int,choices=range(2,7),required=True); ap.add_argument('--py',type=int,choices=range(2,7),required=True); ap.add_argument('--contrast',type=float,required=True); ap.add_argument('--nz',type=int,choices=(2,4,8),required=True); ap.add_argument('--ysplit',type=int,choices=(1,2,3,24),required=True); a=ap.parse_args();PY=a.py;NZ=a.nz;YCOUNT=(a.ysplit,)*5;YWIDTH=[(v-u)/n for u,v,n in zip(YFACE,YFACE[1:],YCOUNT) for _ in range(n)];LOW=range(a.ysplit,4*a.ysplit);UP=range(2*a.ysplit,3*a.ysplit);
    if a.ysplit==24:
        YWIDTH=[0.7936507936507936, 0.7936507936507936, 0.7936507936507936, 0.7936507936507936, 0.7936507936507936, 0.7936507936507936, 0.7936507936507936, 0.7936507936507936, 0.7936507936507936, 0.7054673721340388, 0.7054673721340388, 0.7054673721340388, 0.7054673721340388, 0.7054673721340388, 0.7054673721340388, 0.7936507936507936, 0.7936507936507936, 0.7936507936507936, 0.7936507936507936, 0.7936507936507936, 0.7936507936507936, 0.7936507936507936, 0.7936507936507936, 0.7936507936507936];LOW=range(7,17);UP=range(9,15)
    SCALE=a.contrast;assert 0<=SCALE<=1;PAT=1+SCALE*(SI-1);PX=tuple(a.px);XE=np.eye(sum(PX));XH=np.eye(sum(PX));PHI=a.phi;ALPHA=a.graze;t=np.deg2rad(PHI);g=np.deg2rad(ALPHA)
    GRAZE=np.sin(g);KX=K0*np.cos(g)*np.cos(t);KY=K0*np.cos(g)*np.sin(t);POL=(-np.sin(t),np.cos(t)) if a.pol=="s" else GRAZE*np.array((np.cos(t),np.sin(t)))
    main(a.p,a.m,a.n,a.out,a.method,a.port_order)
