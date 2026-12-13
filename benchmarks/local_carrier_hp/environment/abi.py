import importlib.metadata as md
import json, os, sys, shutil
from pathlib import Path
import numpy as np, scipy, mpi4py
from mpi4py import MPI
import petsc4py, slepc4py
from petsc4py import PETSc
from slepc4py import SLEPc
import basix, ufl, ffcx, dolfinx, dolfinx_mpc, gmsh, pyvista, pytest
comm = MPI.COMM_WORLD
prefix = Path(os.environ["MYFENICS_PREFIX"]).resolve()
assert comm.size == int(sys.argv[1])
assert PETSc.ScalarType is np.complex128 and PETSc.IntType is np.int32
assert dolfinx.default_scalar_type is np.complex128
assert PETSc.Sys.hasExternalPackage("mumps")
assert MPI.get_vendor()[0] == 'MPICH'
assert PETSc.COMM_WORLD.size == comm.size
assert comm.allreduce(comm.rank + 1) == comm.size*(comm.size+1)//2
version = {m.__name__:getattr(m, '__version__',None) for m in
           (np, scipy, mpi4py, petsc4py, slepc4py, basix, ufl, ffcx, dolfinx, gmsh, pyvista, pytest)}
version.update(dolfinx_mpc=md.version('dolfinx_mpc'), python=sys.version.split()[0],
               petsc=PETSc.Sys.getVersion(), slepc=SLEPc.Sys.getVersion(), mpi=MPI.get_vendor(),
               scalar=PETSc.ScalarType.__name__, index=PETSc.IntType.__name__,
               mumps=json.loads(next((prefix/'conda-meta').glob('mumps-mpi-*.json')).read_text())['version'])
assert tuple(map(int, petsc4py.__version__.split('.'))) == PETSc.Sys.getVersion()
assert tuple(map(int, slepc4py.__version__.split('.'))) == SLEPc.Sys.getVersion()
libs = sorted({s.split()[-1] for s in Path('/proc/self/maps').read_text().splitlines()
               if any('/'+k in s for k in ['libmpi.so','libpetsc.so','libslepc.so','libdolfinx','libzmumps'])})
paths = [sys.executable,shutil.which('mpiexec'),MPI.__file__,PETSc.__file__,SLEPc.__file__,dolfinx.cpp.__file__,dolfinx_mpc.cpp.__file__]+libs
assert all(Path(p).resolve().is_relative_to(prefix) for p in paths), paths
assert sum('/libmpi.so' in p for p in libs)==1
threads = [os.environ[k] for k in ['OMP_NUM_THREADS','OPENBLAS_NUM_THREADS','MKL_NUM_THREADS']]
assert threads == ['1']*3
identity = dict(versions=version, paths=paths,threads=threads)
assert all(x == identity for x in comm.allgather(identity))
if comm.rank == 0:
    print(json.dumps(dict(ranks=comm.size, **identity),indent=2))
