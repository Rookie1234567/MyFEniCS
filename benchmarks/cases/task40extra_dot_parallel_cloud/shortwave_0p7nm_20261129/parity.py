#!/usr/bin/env python3
import argparse, json, time, resource
import numpy as np
from scipy import linalg as la
from scipy import sparse as sp

PER=18.51851851851852
K0=2*np.pi/5
SI=complex(.9998851703688496,4.3236152269189515e-6)**2
HALF=22.222222222222225
YLOW=(5.555555555555556,12.962962962962962)
YUP=(7.142857142857142,11.375661375661377)
WX=6.296296296296296
def check(stage):
    d={l.split(':')[0]:l.split()[1] for l in open('/proc/self/status') if l.startswith(('VmRSS:', 'VmSize:', 'VmSwap:', 'Threads:'))}
    assert int(d['VmSwap'])==0 and int(d['Threads'])==1
    print(json.dumps({'stage':stage,**d}),flush=True)
def basis(M,parity):
    m,n=np.meshgrid(np.arange(-M,M+1),np.arange(-M,M+1),indexing='ij')
    m=m.ravel();n=n.ravel(); N=len(m)
    us=[]
    for channel in range(2):
        even=channel==0
        rr=[];cc=[];dd=[]; j=0
        for a in range(0 if even else 1,M+1):
            for b in range(-M,M+1):
                i=(a+M)*(2*M+1)+b+M
                rr.append(i);cc.append(j);dd.append(1 if a==0 else 2**-.5)
                if a:
                    rr.append((-a+M)*(2*M+1)+b+M);cc.append(j);dd.append((1 if even else -1)*2**-.5)
                j+=1
        us.append(sp.csc_matrix((dd,(rr,cc)),shape=(N,j)) if parity else sp.eye(N,format='csc'))
    return m,n,*us

def proj(a,left,right):
    return (right.T@(left.T@a).T).T

def solve(A,b):
    return la.solve(A,b,check_finite=False,assume_a='gen')

def blocks(m,n,ux,uy,kx,ky,ybounds,kind):
    X=kx+m*2*np.pi/(PER*K0); Y=ky+n*2*np.pi/(PER*K0)
    ul=(ux,uy)
    if kind=='plane':
        E=np.eye(len(m),dtype=complex)*SI
    elif kind=='air':
        E=np.eye(len(m),dtype=complex)
    else:
        ylo,yhi=ybounds;wy=yhi-ylo
        dm=m[:,None]-m[None,:];dn=n[:,None]-n[None,:]
        E=(SI-1)*(WX*wy/PER**2)*np.sinc(dm*WX/PER)*np.sinc(dn*wy/PER)*np.exp(-2j*np.pi*dn*((ylo+yhi)/2-PER/2)/PER)
        np.fill_diagonal(E,1+(SI-1)*WX*wy/PER**2)
    # Y preserves x parity; X changes it. Ez has the same parity as Ey.
    C=proj(E,uy,uy)
    U=np.concatenate([uy.T@(u.multiply(a[:,None])).toarray() for u,a in zip(ul,(X,Y))],axis=1)
    B=solve(C,U)
    P=-(U.T@B)
    P.flat[::P.shape[0]+1]+=1
    D=np.concatenate([ux.T@(u.multiply(a[:,None])).toarray() for u,a in zip(ul,(-Y,X))],axis=1)
    Q=-(D.T@D).astype(complex)
    sz=ux.shape[1]
    Q[:sz,:sz]+=proj(E,ux,ux); Q[sz:,sz:]+=C
    identx=np.eye(sz); identy=np.eye(C.shape[0])
    maskx=(proj(E,ux,ux)-identx)/(SI-1)
    masky=(C-identy)/(SI-1)
    return P,Q,B,maskx,masky

def modes(P,Q):
    A=P@Q
    v,W=la.eig(A,overwrite_a=True,check_finite=False)
    beta=np.sqrt(v);beta[beta.imag<0]*=-1
    # Passive layers use the nonnegative imaginary square root.
    assert np.min(np.abs(beta))>1e-7
    V=(Q@W)/beta[None,:]
    r1=np.linalg.norm(P@V-W*beta)/np.linalg.norm(W*beta)
    r2=np.linalg.norm(Q@W-V*beta)/np.linalg.norm(V*beta)
    assert max(r1,r2)<1e-10, (r1,r2)
    return W,V,np.exp(1j*K0*beta*HALF),float(max(r1,r2)),beta

def admittance(m,n,ux,uy,kx,ky,e):
    X=kx+m*2*np.pi/(PER*K0); Y=ky+n*2*np.pi/(PER*K0)
    b=np.sqrt(e-X*X-Y*Y+0j); b[b.imag<0]*=-1
    u=(ux,uy); ab=((b+X*X/b,X*Y/b),(X*Y/b,b+Y*Y/b))
    return np.block([[ (u[i].T@u[j].multiply(ab[i][j][:,None])).toarray() for j in range(2)] for i in range(2)])
def load(W,V,F,Yb):
    YW=Yb@W
    G=solve(V+YW,V-YW)
    R=F[:,None]*G*F
    Ep=W+W@R; Jp=V-V@R
    Y=solve(Ep.T,Jp.T).T
    return Y,R,Ep

def main(M,parity,kind):
    tick=time.monotonic()
    kx=0. if parity else np.sin(np.deg2rad(88))*np.cos(np.pi/2)
    ky=np.sin(np.deg2rad(88))
    m,n,ux,uy=basis(M,parity)
    check('start')
    y0=admittance(m,n,ux,uy,kx,ky,1.)
    ys=admittance(m,n,ux,uy,kx,ky,SI)
    layers=[]
    yl=ys
    for name,rect in [('lower',YLOW),('upper',YLOW if kind=='identical' else YUP)]:
        check(name+'_pre_eig')
        p,q,B,Ax,Ay=blocks(m,n,ux,uy,kx,ky,rect,kind)
        W,V,F,eigres,beta=modes(p,q)
        del p,q
        yl,R,Ep=load(W,V,F,yl)
        layers.append((W,V,F,R,Ep,eigres,beta,B,Ax,Ay))
        check(name+'_post')
    X=np.zeros(len(m),complex); X[(m==0)&(n==0)]=-1.
    e_inc=np.r_[ux.T@X, np.zeros(uy.shape[1],complex)]
    E_top=solve(y0+yl,2*(y0@e_inc))
    E_r=E_top-e_inc
    sz=ux.shape[1]; nflux=np.real(np.vdot(e_inc,y0@e_inc))
    def tang(full):
        return np.stack([ux@full[:sz],uy@full[sz:]],axis=1)
    def flow(E,J):
        return -np.real(np.vdot(E,J))/nflux
    def trace(q):
        return [[[float(c.real),float(c.imag)] for c in row] for row in tang(q)]
    Rtot=-flow(E_r,y0@E_r); flux_top=flow(E_top,y0@(E_r-e_inc))
    E=E_top
    J_top=y0@(E_r-e_inc)
    fluxes=[flux_top]
    closure=[]
    absorption=[]
    for W,V,F,R,Ep,er,beta,B,Ax,Ay in layers[::-1]:
        a=solve(Ep,E)
        # Solve b at bottom directly rather than divide by the decaying factor.
        k=len(closure)
        next_Y=ys if k else None
        if next_Y is None:
            Wl,Vl,Fl,Rl,Epl,*_=layers[0]
            next_Y=solve(Epl.T,(Vl-Vl@Rl).T).T
        YW=next_Y@W
        b=solve(V+YW,(V-YW)@(F*a))
        J=V@(-a+F*b)
        closure.append(float(max(np.linalg.norm(J-J_top)/np.linalg.norm(J_top),np.linalg.norm(W@(a+F*b)-E)/np.linalg.norm(E))))
        E=W@(F*a+b);J_top=V@(-F*a+b)
        fluxes.append(flow(E,J_top))
        def integral(order):
            knots, weights=np.polynomial.legendre.leggauss(order)
            d=(knots+1)*HALF/2
            A0=a[:,None]*np.exp((1j*K0*beta[:,None])*d)
            B0=b[:,None]*np.exp((1j*K0*beta[:,None])*(HALF-d))
            et=W@(A0+B0); ez=-B@(V@(B0-A0))
            power=np.real(np.sum(et[:sz].conj()*(Ax@et[:sz]),axis=0)
                          +np.sum(et[sz:].conj()*(Ay@et[sz:]),axis=0)
                          +np.sum(ez.conj()*(Ay@ez),axis=0))
            return float(K0*SI.imag*HALF/2*(weights@power)/nflux)
        al,ah=integral(64),integral(96)
        flux_loss=fluxes[-2]-fluxes[-1]
        assert max(abs(al-ah),abs(ah-flux_loss))<3e-11,(al,ah,flux_loss)
        absorption.append([al,ah,flux_loss])

    Tinterface=flow(E,-ys@E)
    closure.append(float(np.linalg.norm(J_top+ys@E)/np.linalg.norm(J_top)))
    xx=kx+m*2*np.pi/(PER*K0); yy=ky+n*2*np.pi/(PER*K0)
    bz_air=np.sqrt(1-xx*xx-yy*yy+0j)
    bz_si=np.sqrt(SI-xx*xx-yy*yy+0j)
    cap=3.7037037037037037
    def shift(e,bz):
        phase=np.exp(1j*K0*bz*cap)
        return np.r_[ux.T@(phase*(ux@e[:sz])),uy.T@(phase*(uy@e[sz:]))]
    E_r=shift(E_r,bz_air)*np.exp(1j*K0*np.cos(np.deg2rad(88))*cap)
    E=shift(E,bz_si)*np.exp(1j*K0*np.cos(np.deg2rad(88))*cap)
    Ttot=flow(E,-ys@E)
    Acap=Tinterface-Ttot
    assert max(closure)<1e-10, closure
    assert abs(1-Rtot-flux_top)<1e-10 and abs(fluxes[-1]-Tinterface)<1e-10
    if kind in ('plane','air'):
        b0=np.cos(np.deg2rad(88)); bs=np.sqrt(SI-ky*ky)
        rr=(b0-bs)/(b0+bs)
        if kind=='air':rr*=np.exp(1j*K0*b0*4*HALF)
        assert abs(tang(E_r)[(m==0)&(n==0),0][0]+rr*np.exp(2j*K0*b0*cap))<5e-11
        assert np.max(np.abs(tang(E_r)[~((m==0)&(n==0))]))<1e-11
    check('end')
    return dict(M=M,parity=parity,kind=kind,size=len(e_inc),m=m.tolist(),n=n.tolist(),
        top=trace(E_r),bottom=trace(E),R=float(Rtot),T=float(Ttot),substrate_A=float(Acap),layers_A=np.negative(np.diff(fluxes)).tolist(),
        volume_absorption=absorption,eigen_res=[x[5] for x in layers],interface_res=closure,elapsed=time.monotonic()-tick,
        process_peak_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('M',type=int);parser.add_argument('kind',choices=['distinct','plane','air','identical'])
    parser.add_argument('--full',action='store_true');parser.add_argument('out')
    a=parser.parse_args()
    result=main(a.M,not a.full,a.kind)
    with open(a.out,'w') as f:json.dump(result,f,allow_nan=False)
    print({k:v for k,v in result.items() if k not in ('m','n','top','bottom')},flush=True)
