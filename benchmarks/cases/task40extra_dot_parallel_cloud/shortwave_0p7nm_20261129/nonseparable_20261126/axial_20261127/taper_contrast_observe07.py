"""Raw FE versus volume readout when substrate fixed and inclusion contrast scaled."""
import json,numpy as np
from pathlib import Path
from saved_analytic_volume07 import work

def main():
    out={}
    enc=lambda v:np.stack((v.real,v.imag),axis=-1).tolist()
    dec=lambda v:np.array(v)[...,0]+1j*np.array(v)[...,1]
    for prefix in ('125','25','5','1'):
        tag='taper_eta_'+prefix
        d=json.loads(Path(tag+'.json').read_text());t=d['contrast_multiplier']
        result=work(tag)['results']
        for mn,ch in result.items():
            for k in ch.values():
                # work() applies unscaled contrast. Only analytic-source readout needs eta here.
                k['analytic_volume']=enc(t*dec(k['analytic_volume']))
                k['volume_power']*=t*t
                k.pop('complex_diff')
                k.pop('complex_rel')
                k.pop('ratio')
        out[str(t)]={'resid':d['independent'],'iters':d['iterations'],'peak_mib':d['peak_mib'],
                     'energy_error':d['energy'],'outputs':result}
        Path('taper_contrast_observe07.json').write_text(json.dumps(out,indent=2))
        print(t,result['(-1, -46)']['R']['trace_power'],result['(-1, -46)']['R']['volume_power'],flush=True)
if __name__=='__main__': main()
