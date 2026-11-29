import os,sys,types,importlib.util,json,hashlib,time,math,resource,subprocess,shutil
from pathlib import Path
import numpy as np
import torch
out=Path(__file__).resolve().parent
base=out.parent
donor=base/'preparation/gate_cd_geometry_r0.1_z1'
mat=base/'source/input/pstddm_p6_convergence_workstation/gate_cd_13p5_materials.json'
vendor=Path('/home/fenics/Projects/multiphysics/multiphysics/cem/torcwa')
def sha(p): return hashlib.sha256(p.read_bytes()).hexdigest()
def record(name,data):
 p=out/name
 t=p.with_suffix('.new')
 t.write_text(json.dumps(data,indent=2,allow_nan=False)+'\n');t.replace(p)
def check(x,msg):
 if not x:raise RuntimeError(msg)
package=types.ModuleType('gatecd_vendor');package.__path__=[str(vendor)]
sys.modules[package.__name__]=package
from gatecd_vendor.rcwa import rcwa
torch.set_num_threads(1);torch.set_num_interop_threads(1);torch.set_default_dtype(torch.float64)
geom=donor/'geometry_r0.1_z1.npz';meta=donor/'geometry_r0.1_z1.json'
check(sha(geom)=='bb2072f99f83273968288dbda0cd3acbdea0611956d0830367730d9035ed00b8' and sha(meta)=='9e2d6f891548171b8af1eca5acd040442c2809a7c1cc6d3cfc68bc89d2ff3163','geometry identity')
check(sha(mat)=='e93d059b5aba540242b8b56590ca539b2f9f79a0e3dc788b3de4a90ec86bb1ad','material identity')
meta_json=json.loads(meta.read_text()); nmap=json.loads(mat.read_text())['n_k']
eps={k:complex(*v)**2 for k,v in nmap.items()}
old=meta_json['physical_materials']; names=list(nmap)
with np.load(geom) as f:
 d=f['delta'].reshape(39,500,500);b=f['beta'].reshape(d.shape); labels=np.full(d.shape,255,np.uint8)
 for i,k in enumerate(names):
  mask=(d==np.float32(old[k]['delta']))&(b==np.float32(old[k]['beta']))
  check((labels[mask]==255).all(),'duplicate ID');labels[mask]=i
 check(np.all(labels<255),'unmapped ID')
 h=f['cdz'][:,0].copy();pitch=f['pitch'].tolist()
check(pitch==[50.,50.] and abs(h.sum()-230.)<1e-11,'geometry dimensions')
del d,b
layers=[]
for i in reversed(range(39)):
 if layers and np.array_equal(labels[i],labels[layers[-1][0]]):layers[-1][1]+=h[i]
 else:layers.append([i,h[i]])
# Reflection power is invariant under the top 10 nm of air; include it for the FEM plane.
# The lower 10 nm of homogeneous Si is continuous with its semi-infinite substrate.
e=torch.tensor([eps[k] for k in names],dtype=torch.complex128)
class ExactPixelRCWA(rcwa):
 def _material_conv(self,material):
  conv=super()._material_conv(material)
  X,Y=torch.meshgrid(self.order_x,self.order_y,indexing='ij')
  dx=(X.flatten()[:,None]-X.flatten()[None,:])/material.shape[0]
  dy=(Y.flatten()[:,None]-Y.flatten()[None,:])/material.shape[1]
  # Integrate constant values over each rectangular pixel; midpoint phase shifts
  # all layers by the same lateral origin and cancels in specular reflection.
  return conv*torch.sinc(dx)*torch.sinc(dy)
def solve(mx,my,kind,flat=False):
 start=time.monotonic();sim=(ExactPixelRCWA if kind=='pixel_exact' else rcwa)(freq=1/13.5,order=[mx,my],L=pitch,dtype=torch.complex128,device=torch.device('cpu'),stable_eig_grad=False)
 az=math.radians(84.);theta=math.radians(89.1);kz=math.cos(theta)
 sim.add_input_layer(eps=1.);sim.add_output_layer(eps=eps['Si']);sim.set_incident_angle(inc_ang=theta,azi_ang=az)
 sim.add_layer(thickness=10.,eps=1.)
 if not flat:
  for j,thick in layers:
   l=labels[j]; value=eps[names[int(l[0,0])]] if np.all(l==l[0,0]) else e[torch.as_tensor(l,dtype=torch.long)]
   sim.add_layer(thickness=float(thick),eps=value)
 sim.add_layer(thickness=10.,eps=eps['Si'])
 sim.solve_global_smatrix()
 N=(2*mx+1)*(2*my+1);z=mx*(2*my+1)+my
 v=torch.zeros(2*N,dtype=torch.complex128);v[z]=-math.sin(az);v[N+z]=math.cos(az)
 ex,ey=(sim.S[1]@v).reshape(2,N)[:,z].tolist()
 s=-math.sin(az)*ex+math.cos(az)*ey
 pp=(math.cos(az)*ex+math.sin(az)*ey)/kz
 rt=abs(s)**2+abs(pp)**2
 xk,yk=complex(sim.Kx_norm_dn[z]),complex(sim.Ky_norm_dn[z])
 check(max(abs(xk-math.sin(theta)*math.cos(az)),abs(yk-math.sin(theta)*math.sin(az)))<1e-12,'incident direction')
 check(0<=rt<=1.0000001,'nonphysical specular R')
 return dict(mx=mx,my=my,harmonics=N,form=kind,R00=rt,R00_s=abs(s)**2,R00_p=abs(pp)**2,r_s=[s.real,s.imag],r_p=[pp.real,pp.imag],seconds=time.monotonic()-start,peak_process_rss_bytes=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss*1024)
with torch.inference_mode():
 control=solve(1,1,'pixel_exact',flat=True)
 kz=math.sin(math.radians(.9));beta=np.sqrt(eps['Si']-(1-kz*kz))
 expected=float(abs((kz-beta)/(kz+beta))**2)
 check(abs(control['R00']-expected)<1e-10,'flat Fresnel control')
 record('identity.json',dict(geometry_sha256=sha(geom),material_sha256=sha(mat),vendor=str(vendor),solver_sha256=sha(vendor/'rcwa.py'),eigen_helper_sha256=sha(vendor/'torch_eig.py'),adapter_sha256=sha(Path(__file__)),torch_version=torch.__version__,lambda_nm=13.5,theta_deg=89.1,phi_deg=84.,polarization='S',n_k=nmap,layers=len(layers),flat_R=control['R00'],analytic_flat_R=expected,criterion='Two successive paired order changes at most 2e-5 absolute R; two independent x/y refinements and a final refinement must confirm this scale.'))
 def calc(mx,my,kind='pixel_exact'):
  filename=f'{kind}_{mx}_{my}.json';p=out/filename
  if p.exists(): return json.loads(p.read_text())
  print('start',mx,my,kind,flush=True);r=solve(mx,my,kind);record(filename,r);print('done',mx,my,kind,r['R00'],r['seconds'],flush=True);return r
 vals=[]
 for m in (2,4,6,8,10,12,14,16):
  r=calc(m,m);vals.append(r['R00'])
  if len(vals)>=3 and max(abs(vals[-2]-vals[-1]),abs(vals[-3]-vals[-2]))<=2e-5:
   dx=calc(m+1,m);dy=calc(m,m+1);fine=calc(m+1,m+1)
   band=max(abs(v['R00']-r['R00']) for v in (dx,dy,fine))
   if band<=2e-5:
    point=calc(m+1,m+1,'vendor_raster');record('converged.json',dict(reference=fine,checked_max_change=band,last_three=vals[-3:],raster_delta=point['R00']-fine['R00']));break

