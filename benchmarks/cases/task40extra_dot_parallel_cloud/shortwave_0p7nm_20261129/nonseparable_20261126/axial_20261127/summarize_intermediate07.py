"""Compare last-scatter complex terms using a strictly closed error budget."""
import json,numpy as np
from pathlib import Path
from taper_intermediate07 import TARGET,enc,load,co,ref_expected
from born2_taper_continuum07 import P,params,kt
CUTS=(56,88,140,220,320)

def read(fe,ref,second=False):
    suffix='_b2' if second else ''
    r=np.load(ref+suffix+'.npz')
    f=np.load(fe+suffix+'.npz')
    ij=f['ij']; C=f['coef']; mode=np.max(abs(ij),axis=1)
    M=mode.max()
    ijr=r['ij']
    rs=(ijr[:,0]+M)*(2*M+1)+ijr[:,1]+M
    CR=np.zeros_like(C);CR[rs]=r['coef']
    return ij,C,CR,mode

def fem_expected(name,second,refdat):
    key=str(TARGET)
    obs=load('taper_contrast_observe07')
    if second:
        eta=np.array([.125,.25,.5,1.])
        iw=np.linalg.inv(eta[:,None]**np.arange(4)[None,:])[1]
        return sum(w*co([obs[str(t)]['outputs'][key][p]['analytic_volume'] for p in ('R','T')])/t for w,t in zip(iw,eta))
    v=load('taper_axis_refinement07')[name]['weakest_target_R']
    if name=='taper_eta_1':
        return co([obs['1.0']['outputs'][key][p]['analytic_volume'] for p in ('R','T')])
    f=load('taper_axis_refinement07')[name]
    return np.stack([co(v['analytic_volume']),np.full(2,np.nan+1j*np.nan)])

def run(name,second=False):
    ij,F,R,mode=read(f'intermediate_{name}_320','intermediate_ref_56_96_5',second)
    f0=fem_expected(name,second,None)[0]
    refdata=load('taper_spectral_vie07_56_96_5')
    r0=(co(refdata['second']) if second else ref_expected(56,96,5).reshape((2,1,2)))[0,0]
    # Convert both outgoing s/p components to a common unit-incident-flux norm.
    Y=params([TARGET])[1][0]
    scale=np.sqrt(Y.real/np.sin(np.deg2rad(1)))
    F=F[:,0]*scale;R=R[:,0]*scale;f0*=scale;r0*=scale
    D=f0-r0
    d=F-R
    log={}
    proj=lambda p:np.vdot(D,p).real/(np.vdot(D,D).real)
    err=lambda p:np.linalg.norm(p)/np.linalg.norm(D)
    q2=1-np.sum((kt+ij*.7/P)**2,axis=1)
    classification={
      'specular':(ij==0).all(axis=1),
      'air_cutoff_abs_q2_lt_0p02_nonzero':(abs(q2)<.02)&np.any(ij!=0,axis=1),
      'air_open_rest':q2>=.02,
      'air_closed_rest':q2<=-.02,
      'within_three_orders_of_target':np.max(abs(ij-np.asarray(TARGET)),axis=1)<=3,
      'outside_ref_cutoff_and_inside_FE_88':(mode>56)&(mode<=88),
      'outside_FE_88':mode>88}
    sizes=np.linalg.norm(d,axis=1)
    ps=(d*D.conj()).real.sum(1)/np.vdot(D,D).real
    log['direct_error_flux_amplitude']=float(np.linalg.norm(D))
    log['direct_FE_reference_relative_error']=float(np.linalg.norm(D)/np.linalg.norm(r0))
    log['closure_by_cutoff']={str(c):{'FE_relative_to_error':err(F[mode<=c].sum(0)-f0),
       'reference_relative_to_error':err(R[mode<=c].sum(0)-r0),
       'FE_abs_flux_amplitude':float(np.linalg.norm(F[mode<=c].sum(0)-f0))} for c in CUTS}
    log['groups']={n:{'n_modes':int(mask.sum()),'signed_projection':proj(d[mask].sum(0)),
      'magnitude_relative_to_error':err(d[mask].sum(0)),'largest_individual_fraction':float(sizes[mask].max()/np.linalg.norm(D))}
      for n,mask in classification.items()}
    log['ranked']=[dict(mode=ij[i].tolist(),q2=float(q2[i]),project=float(ps[i]),
                         scaled_amplitude=float(sizes[i]/np.linalg.norm(D)),FE=enc(F[i]).tolist(),reference=enc(R[i]).tolist())
                  for i in np.argsort(-abs(ps))[:40]]
    return log

def main():
    out={'baseline_full':run('taper_eta_1'),'xy_full':run('taper_axis_xy_only'),'baseline_second':run('taper_eta_1',True)}
    Path('taper_intermediate_summary07.json').write_text(json.dumps(out,indent=2))
    for k,d in out.items():
        print(k,'abs',d['direct_error_flux_amplitude'],'rel',d['direct_FE_reference_relative_error'])
        print(d['closure_by_cutoff']);print(d['groups'])
        print([(x['mode'],round(x['project'],4),round(x['scaled_amplitude'],4)) for x in d['ranked'][:12]])
if __name__=='__main__':main()
