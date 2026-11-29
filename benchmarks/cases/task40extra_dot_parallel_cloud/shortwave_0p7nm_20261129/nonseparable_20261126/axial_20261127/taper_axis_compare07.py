"""Matched direction-only p2 refinement using the independent continuum benchmark."""
from pathlib import Path
import json,re
import numpy as np
from saved_analytic_volume07 import work
from consolidate_taper_spectral07 import co,rel,select
def main():
    def read(tag):return json.loads(Path(tag+'.json').read_text())
    refd=read('taper_spectral_vie07_88_120_6')
    assert refd['history'][-1]['relative_field_delta']<2e-9
    ref=select(refd)
    targets=[str(tuple(i)) for i in refd['orders']]
    out={}
    for tag in ('taper_eta_1','taper_axis_z_only','taper_axis_xy_only','p2_chunk07_space'):
        d=read(tag)
        if tag=='taper_eta_1':
            v=read('taper_contrast_observe07')['1.0']['outputs']
        elif tag=='p2_chunk07_space':
            old=read('saved_analytic_volume07')[tag]['results']
            v={re.sub(r'np.int64\((-?\d+)\)',r'\1',k):a for k,a in old.items()}
        else: v=work(tag)['results']
        out[tag]={k:d[k] for k in ('p','nx','ny','nz','ndof','included_orders','independent','iterations','peak_mib','total_s')}
        out[tag]['weakest_target_R']=v['(-1, -46)']['R']
        for r in ('trace','analytic_volume'):
            q=co([[v[t][j][r] for t in targets] for j in ('R','T')])
            out[tag][r+'_complex_rel']=rel(q,ref).tolist()
        Path('taper_axis_refinement07.json').write_text(json.dumps(out,indent=2))
        print(tag,np.round(100*np.array(out[tag]['analytic_volume_complex_rel']),4),flush=True)
if __name__=='__main__':
    main()
