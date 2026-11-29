import argparse
import hashlib
import json
import pathlib
import subprocess
import sys

import numpy as np

parser = argparse.ArgumentParser(description='Audit saved same-grid gate_cd FFT and direct solves without running a solver.')
parser.add_argument('--scope',type=pathlib.Path,required=True)
parser.add_argument('--direct-case',default='gate_cd_13p5_p6_h10_direct_retry1',
 choices=('gate_cd_13p5_p6_h10_direct','gate_cd_13p5_p6_h10_direct_retry1'))
args = parser.parse_args()
scope = args.scope.resolve(strict=True)
source = scope/'source'
sys.path.insert(0,str(source))
from src.geometry.gate_cd_rectangles import AUTHORITY_DIR,load_gate_cd_geometry
from src.io.input_loader import load_dat_input
from src.runners.gate_cd_cartesian_fft import build_config,load_materials
from src.solvers.cartesian_fft_direct_reference import field_errors
from src.solvers.cartesian_fft_pilot import physical_surface_action, quadrature_apply
from src.solvers.cartesian_nedelec import CartesianNedelec,MaterialBox

inputs=scope/'source/input/pstddm_p6_convergence_workstation'
cases={'fft':scope/'runs'/'gate_cd_13p5_p6_h10_fft','direct':scope/'runs'/args.direct_case}
physics_paths=('src/geometry/gate_cd_rectangles.py','src/solvers/cartesian_nedelec.py',
               'src/solvers/cartesian_fft_direct_reference.py','src/solvers/cartesian_fft_pilot.py',
               'src/solvers/cartesian_fft_background.py')
def read(p):return json.loads(p.read_text())
def sha(p):
 with p.open('rb') as stream:
  return hashlib.file_digest(stream,'sha256').hexdigest()
m={name:read(p/'run_manifest.json') for name,p in cases.items()}
for key in ('geometry','mode_count','degree','angle_deg','materials_sha256','field_formulation','mode_phase_gauge'):
 assert m['fft'][key]==m['direct'][key],key
axes,rectangles,_=load_gate_cd_geometry(scope/'preparation'/AUTHORITY_DIR)
index,_=load_materials(inputs/'gate_cd_13p5_materials.json')
cfg,modes=build_config(load_dat_input(inputs/'gate_cd_13p5_p6_h10_fft.dat').document,index,axes)
space=CartesianNedelec(axes,6,(cfg.kx,cfg.ky),materials=[
  MaterialBox(f"{item['region']}_{i:04d}",index[item['region']]**2,item['bounds_nm'])
  for i,item in enumerate(rectangles)
],eps_air=1.+0j,k0=cfg.k0)

fields={}; result={}
powers={}
for name,p in cases.items():
 s=read(p/'supervision.json')
 d=read(p/'run_summary.json')
 identity=read(p/'supervisor_identity.json')
 assert s['source_sha']==d['source_sha']==m[name]['source_sha']==identity['source_sha']
 for dependency in (*physics_paths,'src/runners/gate_cd_cartesian_fft.py','scripts/run_case.py',
                    'benchmarks/pstddm_partition_pilot/supervise.py'):
  frozen_bytes=subprocess.check_output(['git','-C',str(source),'show',f"{identity['source_sha']}:{dependency}"])
  assert hashlib.sha256(frozen_bytes).hexdigest()==identity['source_hashes'][dependency],dependency
  if dependency in physics_paths:
   assert sha(source/dependency)==identity['source_hashes'][dependency],dependency
 a=read(p/'artifact_hashes.json')
 v=p/'gate_cd_vectors.npz'
 q=p/'gate_cd_modes.json'
 for k in ('run_manifest.json','run_summary.json','gate_cd_vectors.npz','gate_cd_modes.json'):
  assert sha(p/k)==a[k]['sha256']
 assert d['residual_vectors_sha256']==sha(v)
 with np.load(v,allow_pickle=False) as f:
  fields[name]={key:f[key] for key in ('solution','rhs','residual')}
  residual=float(np.linalg.norm(fields[name]['residual'])/np.linalg.norm(fields[name]['rhs']))
 audit=quadrature_apply(space,fields[name]['solution'])+physical_surface_action(space,cfg,modes,fields[name]['solution'])
 audit-=fields[name]['rhs']
 audit_relative=float(np.linalg.norm(audit)/np.linalg.norm(fields[name]['rhs']))
 audit_saved_difference=float(np.linalg.norm(audit-fields[name]['residual'])/np.linalg.norm(fields[name]['rhs']))
 modes_output=read(q)
 powers[name]={(x['side'],x['m'],x['n'],x['polarization']):x for x in modes_output}
 assert len(powers[name])==748
 r=sum(x['power_fraction'] for x in modes_output if x['side']=='top')
 t=sum(x['power_fraction'] for x in modes_output if x['side']=='bottom')
 a_volume=sum(d['power']['A_volume_by_material'].values())
 samples=read(p/'resource_samples.json')
 cgroup_path=identity['cgroup_path']
 unit=cgroup_path.rsplit('/',1)[1]
 status=subprocess.run(['systemctl','--user','show',unit,'-p','MemoryPeak','--value'],text=True,capture_output=True,check=False)
 recorded=status.stdout.strip() if status.returncode==0 else ''
 result[name]={
   'phase_case_service':unit,'systemd_peak_if_available':int(recorded) if recorded.isdecimal() else None,
   'source_sha':d['source_sha'],'input_sha256':d['input_sha256'],
   'run':str(p),'full_residual_readback':residual,'full_residual_recomputed':audit_relative,
   'recomputed_saved_residual_difference_scaled_by_rhs':audit_saved_difference,'powers':{'R':r,'T':t,'A':a_volume,'energy':r+t+a_volume-1},
   'cgroup_sampled_peak':max(x['cgroup']['memory_current_bytes'] for x in samples),
   'rss_sampled_peak':s['peak_sampled_process_tree_rss_bytes'],
   'task_swap_sampled_peak':max(x['cgroup']['swap_current_bytes'] for x in samples),
   'host_available_sampled_min':min(x['MemAvailable_bytes'] for x in samples),
   'remaining_descendants':s['remaining_descendants'],
   'factor_audit':read(p/'independent_direct_mumps'/'auxiliary_factor_audit.json') if name=='direct' else None,
   'wall_seconds':s['wall_seconds'],'parent_stage_seconds':d['parent_stage_seconds'],
   'result_status':d['status'],'outer_iterations':d.get('outer_iterations'),
   'hashes':{k:v for k,v in a.items() if not k.startswith('cache/')},
   'first_five_top_orders':{str(i):sum(powers[name][('top',i,0,j)]['power_fraction'] for j in ('s','p')) for i in range(-1,-6,-1)},
 }
assert powers['fft'].keys()==powers['direct'].keys()
assert np.array_equal(fields['fft']['rhs'],fields['direct']['rhs'])
result['matched_rhs_bytes']=True
result['same_grid_fields']=field_errors(space,fields['fft']['solution'],fields['direct']['solution'])
for side in ('top','bottom'):
 result[f'{side}_max_mode_power_difference']=max(
    abs(v['power_fraction']-powers['direct'][k]['power_fraction'])
    for k,v in powers['fft'].items() if k[0]==side)
 result[f'{side}_max_mode_complex_amplitude_difference']=max(
    abs(complex(*v['amplitude'])-complex(*powers['direct'][k]['amplitude']))
    for k,v in powers['fft'].items() if k[0]==side)
target=scope/'preparation/gate_cd_13p5_same_grid_audit.json'
with target.open('x') as stream: json.dump(result,stream,indent=2,sort_keys=True);stream.write('\n')
print(target,sha(target))
for r in result.values():
 if isinstance(r,dict):r.pop('hashes',None)
print(json.dumps({k:({kk:vv for kk,vv in v.items() if kk!='factor_audit'} if isinstance(v,dict) else v) for k,v in result.items()}))
