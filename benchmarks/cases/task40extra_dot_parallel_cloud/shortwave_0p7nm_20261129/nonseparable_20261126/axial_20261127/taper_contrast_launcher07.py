"""Isolated sensitivity experiment: scale only inclusion contrast, never substrate."""
from pathlib import Path
import os,runpy,sys,types

root=Path(__file__).resolve().parent.parent
mot=root/'run_tensor_20261127.py'
exp=types.ModuleType('run_tensor_20261127')
exp.__file__=str(mot)
source=mot.read_text()
changes=(
    ('    p,nx,ny,nz=',"    import os\n    eta=float(os.environ['TAPER_CONTRAST_MULTIPLIER'])\n    if not 0<=eta<=1: raise ValueError(eta)\n    contrast=eta*(si-1)\n    p,nx,ny,nz="),
    ('(si-1)*','contrast*'),
    ('k*si.imag*','k*contrast.imag*'),
    ('d=dict(physical_bloch=', 'd=dict(contrast_multiplier=eta,physical_bloch='),
)
for old,new in changes:
    assert old in source,old
    source=source.replace(old,new)
sys.path.insert(0,str(root))
exec(compile(source,str(mot),'exec'),exp.__dict__)
sys.modules['run_tensor_20261127']=exp
runpy.run_path(str(root/'pilot_matrixfree_20261127.py'),run_name='__main__')
