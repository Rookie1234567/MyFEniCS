"""Numerical receipt for independent continuum comparison of the same scaled taper."""
import json,re
from pathlib import Path
import numpy as np
def load(n):return json.loads(Path(n+'.json').read_text())
def co(v):
    v=np.asarray(v)
    return v[...,0]+1j*v[...,1]
def norm(x):return np.linalg.norm(x,axis=-1)
def rel(a,b):return norm(a-b)/norm(b)
def select(a):return co(a['history'][-1]['full_selected'])

def main():
    names=['56_96_5','56_144_6','72_96_5','88_120_6']
    ds={a:load('taper_spectral_vie07_'+a) for a in names}
    assert max(a['history'][-1]['relative_field_delta'] for a in ds.values())<2e-9
    last=ds[names[-1]]; ref=select(last)
    order=[str(tuple(i)) for i in last['orders']]
    rows={}
    for key in ('saved_analytic_volume07','saved_analytic_volume07_extra'):
        for label,v in load(key).items():
            if label.endswith('_quadref'):continue
            d={re.sub(r'np.int64\((-?\d+)\)',r'\1',m):v for m,v in v['results'].items()}
            rows[label]={}
            for mode in ('trace','analytic_volume'):
                fe=co([[d[m][p][mode] for m in order] for p in ('R','T')])
                rows[label][mode]={'complex_rel':rel(fe,ref).tolist(),
                   'power':[[d[m][p]['volume_power' if mode=='analytic_volume' else 'trace_power'] for m in order] for p in ('R','T')]}
    sensitivities={}
    d=load('taper_contrast_observe07')
    t=np.array([.125,.25,.5,1.])
    norm_orders=lambda eta,key: co([[d[str(eta)]['outputs'][m][p][key] for m in order] for p in ('R','T')])/eta
    for nd, key in ((3,'contrast_eta_1_held_out'),(4,'contrast_all_fit')):
       sensitivities[key]={}
       for read in ('trace','analytic_volume'):
          fe=np.array([norm_orders(eta,read) for eta in t])
          fit=np.einsum('ij,jklm->iklm',np.linalg.inv(t[:nd,None]**np.arange(nd)[None,:]),fe[:nd])
          rs=[co(last[x]) for x in ('first','second')]
          sens={label:rel(fit[j],rs[j]).tolist() for j,label in enumerate(('first_complex_rel','second_complex_rel'))}
          if nd==3:
             sens.update(nonlinear_held_out_complex_rel=rel(fe[-1],ref).tolist(),
                heldout_order2_defect_attribution_complex_rel=rel(fe[-1]+rs[0]-fit[0]+rs[1]-fit[1],ref).tolist())
          sensitivities[key][read]=sens
    bor=load('born2_taper_continuum07')
    explicit=co(bor['cases'][str((96,180,5))]['second'])
    assert np.max(rel(co(last['second']),explicit))<.002
    stored=load('born_taper_analytic07')['orders']
    borexact=co([[stored[m][p] for m in order] for p in ('R','T')])
    assert np.max(rel(co(last['first']),borexact))<1e-8
    energy=load('taper_spectral_vie07_56_96_5_energy')['energy_audit']
    out={'orders':last['orders'],'reference':{'case':names[-1],'final':last['history'][-1],
       'comparisons_complex_rel':{k:rel(select(v),ref).tolist() for k,v in ds.items()},
       'z_refinement_fixed_56_max':float(np.max(rel(select(ds[names[0]]),select(ds[names[1]])))),
       'harmonic_refinement_fixed_96_5_max':float(np.max(rel(select(ds[names[0]]),select(ds[names[2]])))),
       'uniform_slab_complex_errors':load('taper_spectral_vie07_uniform_control'),
       'energy_56_96_5':energy,
       'first_estimate_vs_explicit':rel(co(last['first']),borexact).tolist(),
       'second_estimate_vs_explicit':rel(co(last['second']),explicit).tolist()},
       'FE_same_taper':rows,'contrast_attribution':sensitivities,
       'FE_eta_sweep_solver':{k:{s:d[k][s] for s in ('resid','iters','peak_mib','energy_error')} for k in d}}
    Path('taper_spectral_continuum_receipt07.json').write_text(json.dumps(out,indent=2))
    print('REFERENCE',out['reference'])
    print('19M',rows['p2_chunk07_space'])
    print('contrast',sensitivities['contrast_eta_1_held_out']['analytic_volume'])
if __name__=='__main__':main()
