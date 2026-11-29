"""Truncated continuum Maxwell volume integral solve for the scaled taper.
Analytic indicator Fourier coefficients (no raster geometry); z product integration.
No FE fields or operators read. Neumann differences and verification reapplication.
"""
import json,sys
from time import monotonic
from pathlib import Path
import numpy as np
from scipy.fft import fft2,ifft2,next_fast_len
from born2_taper_continuum07 import P,H,k,dh,params,Fourier,plane,quadrature,output_setup,orders,slab_exact
from resource import getrusage,RUSAGE_SELF

def setup(M,nz,p,slab_eta=None):
    s=2*M+1
    loc=np.arange(-M,M+1)
    ij=np.array(np.meshgrid(loc,loc,indexing='ij')).reshape(2,-1).T
    z,g,w,dz,L,R=quadrature(nz,p)
    requested=orders if slab_eta is None else [(0,0)]
    x,y=np.array(requested).T+M
    tid=x*s+y
    WT,WB,Y,Yb=output_setup(requested,z)
    def coefficients(src):
        X=src[tid]
        integ=lambda W:np.einsum('mpzc,mzc,z->mp',W,X,np.tile(w,nz),optimize=False)
        return np.array([1j*k/2*integ(WT)/Y,1j*k/2*integ(WB)/Yb])
    N=next_fast_len(4*M+1)
    r=np.arange(-2*M,2*M+1)
    ai,aj=np.meshgrid(r%N,r%N,indexing='ij')
    ix=r*2*np.pi/P
    def convolve(E):
        if slab_eta is not None: return dh*slab_eta*E
        out=np.empty_like(E)
        U=E.reshape(s,s,len(z),3)
        for i in range(0,len(z),8):
            zi=z[i:i+8]; c=zi/H
            def F(width,center):
                return width[:,None]/P*np.sinc(width[:,None]*ix[None,:]/(2*np.pi))*np.exp(-1j*center[:,None]*ix[None,:])
            fx=F(4.65-1.1*c,-.025+.15*c)
            fy=F(3.85+.76*c,-.125+.26*c)
            ker=np.zeros((len(zi),N,N),complex)
            ker[:,ai,aj]=dh*fx[:,:,None]*fy[:,None,:]
            spec=fft2(ker,axes=(-2,-1),overwrite_x=True)
            for comp in range(3):
                wave=np.zeros_like(spec)
                wave[:,:s,:s]=U[:,:,i:i+8,comp].transpose(2,0,1)
                wave=fft2(wave,axes=(-2,-1),overwrite_x=True)
                wave*=spec
                wave=ifft2(wave,axes=(-2,-1),overwrite_x=True)
                out[:,i:i+8,comp]=wave[:,:s,:s].transpose(1,2,0).reshape(len(ij),len(zi))
        return out

    def green(src,mode_list=None):
        # Independent z solve at each retained harmonic; overwrites supplied source.
        obs=(g+1)/2*dz
        chosen=ij if mode_list is None else np.asarray(mode_list)
        assert len(chosen)==len(src)
        for K in range(0,len(chosen),96):
            batch=chosen[K:K+96]; q,_,_,r,sV,up,dw=params(batch)
            J=src[K:K+96].reshape(len(batch),nz,p,3)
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
                ins=np.exp(1j*k*q[:,None]*(obs if lower else dz-obs))
                val=side[:,:,None,:]*ins[:,None,:,None]+np.einsum('mab,mqbs->mqas',local,proj,optimize=False)
                return val.reshape(len(batch),len(z),2),total
            ups=np.stack((sV,up),axis=1); dws=np.stack((sV,dw),axis=1)
            A,_=cumulative(ups,True); B,at0=cumulative(dws,False)
            A+=np.exp(1j*k*q[:,None]*z)[:,:,None]*(r*at0)[:,None,:]
            F=np.einsum('mzs,msc->mzc',A,ups,optimize=False)+np.einsum('mzs,msc->mzc',B,dws,optimize=False)
            F*=1j*k/(2*q[:,None,None])
            F[:,:,2]-=J.reshape(len(batch),len(z),3)[:,:,2]
            src[K:K+96]=F
        return src
    U0=plane(z)
    mid=M*s+M
    u=np.zeros((len(ij),len(z),3),complex);u[mid]=U0
    src=convolve(u)
    exact=dh*(Fourier(ij[tid],z) if slab_eta is None else np.full((1,len(z)),slab_eta))[:,:,None]*U0[None,:,:]
    err=np.max(abs(exact-src[tid]))/np.max(abs(exact))
    assert err<1e-12,err
    return dict(u=u,src=src,coeff=coefficients,green=green,convolve=convolve,err=err,mid=mid,U0=U0,ij=ij,z=z,w=np.tile(w,nz))

def energy_audit(a,u,src):
    z,w,ij=a['z'],a['w'],a['ij']
    R=T=absorp=0.
    base=slab_exact(0)
    q0=np.sin(np.deg2rad(1))
    for j in range(0,len(ij),64):
        t=ij[j:j+64]; J=src[j:j+64]; E=u[j:j+64]
        # Outgoing s/p tangential fields and admittances in each physical channel.
        WT,WB,Y,Yb=output_setup(t,z)
        calc=lambda W,Y:1j*k/2*np.einsum('mpzc,mzc,z->mp',W,J,w,optimize=False)/Y
        r,tx=calc(WT,Y),calc(WB,Yb)
        spec=(t==0).all(axis=1)
        r[spec,1]+=base[0];tx[spec,1]+=base[1]
        R+=np.sum(abs(r)**2*Y.real)/q0
        T+=np.sum(abs(tx)**2*Yb.real)/q0
        absorp+=k/q0*np.einsum('mzc,mzc,z->',E.conj(),J,w,optimize=False).imag
    return dict(R=R,T=T,A=absorp,energy_gap=1-R-T-absorp)

def run(M,nz,p,iters=10,ports=0):
    a=setup(M,nz,p)
    u=a['u'];src=a['src'];mid=a['mid']; del a['u'],a['src']
    U0=a['U0']
    enc=lambda v:np.stack((v.real,v.imag),axis=-1).tolist()
    Y,Yb=params(orders)[1:3]
    flux=lambda V:np.sum(np.abs(V)**2*np.stack((Y.real,Yb.real)),axis=2)/np.sin(np.deg2rad(1))
    c1=a['coeff'](src)
    out={'indicator_fft_relative_error':a['err'],'first':enc(c1),'orders':orders,'history':[]}
    for i in range(1,iters+1):
        t=monotonic()
        a['green'](src);src[mid]+=U0
        # successive differences, not GMRES's estimate
        du2=0.
        for j in range(0,len(u),64):
            b=src[j:j+64]-u[j:j+64];flat=b.ravel()
            du2+=np.vdot(flat,flat).real
        du=(du2/np.vdot(U0.ravel(),U0.ravel()).real)**.5
        u,src=src,a['convolve'](src)
        c=a['coeff'](src)
        rec={'iter':i,'relative_field_delta':du,'full_selected':enc(c),'power':flux(c).tolist(),
             'elapsed_s':monotonic()-t,'max_rss_MiB':getrusage(RUSAGE_SELF).ru_maxrss/1024}
        if i==1:
            out['second']=enc(c-c1)
        out['history'].append(rec)
        print(M,nz,p,i,du,np.array(rec['power'])[:,0].tolist(),round(rec['elapsed_s'],2),round(rec['max_rss_MiB']),flush=True)
        Path(f'taper_spectral_vie07_{M}_{nz}_{p}'+('_energy' if ports else '')+'.json').write_text(json.dumps(out,indent=2))
        if du<2e-9: break
    if ports:
        out['energy_audit']=energy_audit(a,u,src)
        Path(f'taper_spectral_vie07_{M}_{nz}_{p}_energy.json').write_text(json.dumps(out,indent=2))
        print(out['energy_audit'],flush=True)
    return out
def uniform_control():
    out={}
    for eta in (.125,.25,.5):
        a=setup(0,128,5,eta)
        src=a['src']; ref=slab_exact(eta)-slab_exact(0)
        for _ in range(160):
            a['green'](src); src[0]+=a['U0']
            src=a['convolve'](src)
        pred=a['coeff'](src)[:,0,1]
        err=np.linalg.norm(pred-ref)/np.linalg.norm(ref)
        assert err<3e-6,(eta,pred,ref,err)
        out[str(eta)]=float(err)
    Path("taper_spectral_vie07_uniform_control.json").write_text(json.dumps(out,indent=2))
    print(out,flush=True)
if __name__=='__main__':
    if sys.argv[1:]==['uniform']:uniform_control()
    else: run(*map(int,sys.argv[1:]))
