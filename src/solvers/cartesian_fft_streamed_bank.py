"""Exact streamed storage for the existing two-level Cartesian FFT solver."""

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import shutil
from time import monotonic
from uuid import uuid4

import numpy as np
import scipy
from scipy.linalg import _fblas, _flapack

from src.common.strict_json import atomic_json

from .cartesian_fft_background import Elimination, FFTBackgroundInverse, VerticalBlock, layer_rows
from .cartesian_nedelec import dense_cell_matrix


FORMAT = "cartesian_fft_exact_q_lu_v1"
ARRAY_ARCHIVE_ALLOWANCE = 512 << 10
DISK_RESERVE_BYTES = 380_000_000_000
MIB = 1 << 20


def file_hash(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def statistic(path):
    st = path.stat()
    return st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns


def retire_file_pages(path):
    """Advise the kernel about one finished file owned by this bank."""
    if not hasattr(os,"posix_fadvise") or not hasattr(os,"POSIX_FADV_DONTNEED"):
        return False
    with path.open("rb") as stream:
        try:
            os.posix_fadvise(stream.fileno(),0,0,os.POSIX_FADV_DONTNEED)
        except OSError:
            return False
    return True


def cache_sample():
    relative = next(line[3:] for line in Path("/proc/self/cgroup").read_text().splitlines()
                    if line.startswith("0::"))
    root = Path("/sys/fs/cgroup")/relative.lstrip("/")
    if not (root/"memory.current").is_file():
        return {}
    counters = dict(row.split() for row in (root/"memory.stat").read_text().splitlines())
    return {"cgroup_current_bytes":int((root/"memory.current").read_text()),
            "cgroup_swap_bytes":int((root/"memory.swap.current").read_text()),
            "cgroup_file_bytes":int(counters["file"]),"cgroup_anon_bytes":int(counters["anon"]),
            "cgroup_file_dirty_bytes":int(counters.get("file_dirty","0"))}


def expected_identity(space,dtn,keys,layers_per_group):
    digest = hashlib.sha256()
    for array in (dtn.blocks,):
        digest.update(memoryview(np.ascontiguousarray(array)).cast("B"))
    for q,side,C,D in dtn.aliases:
        digest.update(np.asarray((*q,side),dtype="<i8").tobytes())
        digest.update(memoryview(np.ascontiguousarray(C)).cast("B"))
        digest.update(memoryview(np.ascontiguousarray(D)).cast("B"))
    for array in layer_rows(space):
        a = np.asarray(array,dtype="<i8",order="C")
        digest.update(np.asarray(a.shape,dtype="<i8").tobytes())
        digest.update(memoryview(a).cast("B"))
    here = Path(__file__).resolve().parent
    return {
        "schema":FORMAT,"degree":space.degree,"shape":list(space.shape),
        "axes_as_f64_hex":[[float(x).hex() for x in axis] for axis in space.axes],
        "bloch_xy_complex_hex":[[complex(k).real.hex(),complex(k).imag.hex()] for k in space.kxy],
        "k0_hex":float(space.k0).hex(),
        "layer_keys_as_f64_hex":[[float(dz).hex(),float(eps.real).hex(),float(eps.imag).hex()]
                                 for dz,eps in keys],
        "port_and_row_identity_sha256":digest.hexdigest(),
        "layers_per_group":layers_per_group,"first_layer_stores_exact_recovery":True,
        "numerical_source_sha256":{name:file_hash(here/name) for name in
                                   ("cartesian_fft_background.py","cartesian_nedelec.py")},
        "array_abi":{"numpy":np.__version__,"scipy":scipy.__version__,"byteorder":np.dtype(np.complex128).str,
                     "pivot_dtype":np.dtype(np.int32).str,
                     "scipy_blas_binding_sha256":file_hash(Path(_fblas.__file__)),
                     "scipy_lapack_binding_sha256":file_hash(Path(_flapack.__file__))},
    }


class BlockLayout:
    """Generated solve arrays, independent of the Fourier sector values."""

    def __init__(self,space,keys,layers_per_group=6):
        self.maps,self.faces,_,_ = layer_rows(space)
        self.size = sum(space.sector_sizes)
        self.face_rows = self.faces.shape[1]
        self.layer_rows = self.maps.shape[1]
        self.n_layers = len(keys)
        self.layer_unique = list(dict.fromkeys(keys))
        self.layer_indices = [self.layer_unique.index(key) for key in keys]
        self.ranges = [(lo,min(lo+layers_per_group,len(keys))) for lo in range(0,len(keys),layers_per_group)]
        sequences = [tuple(keys[lo:hi]) for lo,hi in self.ranges]
        self.group_unique = list(dict.fromkeys(sequences))
        self.group_indices = [self.group_unique.index(key) for key in sequences]
        self.groups_active = tuple(i for i,key in enumerate(self.group_unique) if len(key)>1)
        self.expected = {}
        for i in range(len(self.layer_unique)):
            self._expect_elimination(f"l{i}",self.layer_rows)
        for i in self.groups_active:
            self._expect_elimination(f"g{i}",(len(self.group_unique[i])-1)*self.face_rows)
        for i in range(len(self.ranges)+1):
            self._expect_factor(f"i{i}",self.face_rows)
        for i in range(len(self.ranges)):
            for suffix in ("lower","response"):
                self.expected[f"c{i}_{suffix}"] = ((self.face_rows,)*2,np.dtype("complex128"))
        self.payload_bytes = sum(int(np.prod(shape))*dtype.itemsize for shape,dtype in self.expected.values())

    def _expect_factor(self,prefix,n):
        self.expected[prefix+"_lu"] = ((n,n),np.dtype("complex128"))
        self.expected[prefix+"_piv"] = ((n,),np.dtype("int32"))

    def _expect_elimination(self,prefix,n):
        self._expect_factor(prefix,n)
        self.expected[prefix+"_enter"] = ((n,2*self.face_rows),np.dtype("complex128"))
        self.expected[prefix+"_exit"] = ((2*self.face_rows,n),np.dtype("complex128"))

    def pack(self,block):
        result = {}

        def factor(prefix,payload):
            result[prefix+"_lu"],result[prefix+"_piv"] = payload

        def elimination(prefix,eliminate):
            factor(prefix,eliminate.factor)
            result[prefix+"_enter"] = eliminate.interior_boundary
            result[prefix+"_exit"] = eliminate.boundary_interior

        for i in range(len(self.layer_unique)):
            elimination(f"l{i}",block.layers[self.layer_indices.index(i)])
        for i in self.groups_active:
            elimination(f"g{i}",block.groups[self.group_indices.index(i)])
        for i,data in enumerate(block.interface_factors):
            factor(f"i{i}",data)
        for i,(lower,response) in enumerate(block.coupling):
            result[f"c{i}_lower"],result[f"c{i}_response"] = lower,response
        self.validate(result,finite=True)
        return result

    def validate(self,arrays,*,finite=False):
        if set(arrays)!=self.expected.keys():
            raise ValueError("Unexpected FFT block array names")
        for name,(shape,dtype) in self.expected.items():
            value = arrays[name]
            if value.shape!=shape or value.dtype!=dtype:
                raise ValueError(f"Wrong FFT block shape or dtype: {name}")
            if name.endswith("_piv"):
                if np.any(value<np.arange(len(value))) or np.any(value>=len(value)):
                    raise ValueError(f"FFT LU pivots are outside their original row rule: {name}")
            elif finite and not np.isfinite(value).all():
                raise ValueError(f"Nonfinite FFT block data: {name}")

    def unpack(self,arrays):
        self.validate(arrays)

        def factor(prefix):
            return arrays[prefix+"_lu"],arrays[prefix+"_piv"]

        def elimination(prefix,stores_response):
            return Elimination(factor(prefix),arrays[prefix+"_enter"],arrays[prefix+"_exit"],
                               None,stores_response)

        layers = [elimination(f"l{i}",True) for i in range(len(self.layer_unique))]
        groups = {i:elimination(f"g{i}",False) for i in self.groups_active}
        block = VerticalBlock.__new__(VerticalBlock)
        block.size = self.size
        block.layer_maps,block.faces = self.maps,self.faces
        block.layers = [layers[i] for i in self.layer_indices]
        block.layer_batches = tuple((np.flatnonzero(np.asarray(self.layer_indices)==i),layer)
                                    for i,layer in enumerate(layers))
        block.layer_factor_count = len(layers)
        block.group_ranges = self.ranges
        block.groups = [groups.get(i) for i in self.group_indices]
        block.group_factor_count = len(groups)
        block.interface_factors = [factor(f"i{i}") for i in range(len(self.ranges)+1)]
        block.coupling = [(arrays[f"c{i}_lower"],arrays[f"c{i}_response"])
                          for i in range(len(self.ranges))]
        return block


def resident_decode_budget(layout,sector_count,coefficient_rows,ready=0):
    remaining = sector_count-ready
    fields = {
        "loaded_q":ready,"remaining_q":remaining,
        "resident_numeric_array_payload_bytes":ready*layout.payload_bytes,
        "remaining_numeric_array_payload_bytes":remaining*layout.payload_bytes,
        "remaining_python_wrapper_margin_bytes":remaining*(1 << 20),
        "future_krylov_and_work_vector_bytes":45*16*coefficient_rows,
        "single_file_and_conversion_scratch_bytes":3*layout.payload_bytes+(512 << 20),
        "includes_no_new_lu":True,"read_only_complete_archive":True,
    }
    additional = sum(fields[key] for key in (
        "remaining_numeric_array_payload_bytes","remaining_python_wrapper_margin_bytes",
        "future_krylov_and_work_vector_bytes","single_file_and_conversion_scratch_bytes",
    ))
    return additional,fields


@dataclass(frozen=True)
class FactorInventory:
    layer_factor_count: int
    group_factor_count: int


class StreamedFFTBackgroundInverse:
    """One immutable complete q block resident, shared by solves from the same bank."""

    def __init__(self,space,dtn,keys,root,*,admit,report,consumer_identity,read_only=False,
                 publish_receipt=None,resident_complete_sha256=None,required_complete_sha256=None):
        self.space = space
        self.dtn = dtn
        self.keys = keys
        self.root = Path(root)
        self.admit = admit
        self.report = report
        self.publish_receipt = publish_receipt
        self.layout = BlockLayout(space,keys)
        self.cache_advice_success = 0
        self.cache_advice_total = 0
        self.resident = resident_complete_sha256 is not None
        if self.resident and required_complete_sha256 is not None:
            raise ValueError("Specify only one complete FFT archive authority")
        required_sha = resident_complete_sha256 if self.resident else required_complete_sha256
        if required_sha is not None and not read_only:
            raise ValueError("Required complete FFT archives are opened read-only")
        self.read_only = read_only
        self.resident_open_decode_seconds = 0.
        self.resident_open_logical_bytes = 0
        self.resident_solve_seconds = 0.
        self.resident_solve_calls = 0
        identity = expected_identity(space,dtn,keys,6)
        payload = json.dumps(identity,sort_keys=True,separators=(",",":")).encode()
        self.identity_sha256 = hashlib.sha256(payload).hexdigest()
        self.consumer_identity = consumer_identity
        self.blocks = {}
        self.entries = {}
        self.file_bytes = 0
        self.quarantined = []
        self.local_bound = 3*self.layout.payload_bytes + (512 << 20)
        self.sweep_count = 0
        self.sweep_seconds = 0.
        self.q_read_seconds = 0.
        self.q_solve_seconds = 0.
        self.q_projection_seconds = 0.
        self.q_correction_solve_seconds = 0.
        self.qwise_sweeps = 0
        self.last_qwise_sweep = None
        self.q_logical_read_bytes = 0
        self.largest_sample = {}
        self.wall_build = 0.
        self.q_build_seconds = 0.
        self.pack_write_seconds = 0.
        self.pack_hash_seconds = 0.
        self.calibration_read_seconds = 0.
        self.calibration_read_bytes = 0
        self.bank_complete_sha256 = None
        if not self.root.exists():
            if read_only: raise FileNotFoundError(self.root)
            self.root.mkdir()
        self.root = self.root.resolve(strict=True)
        descriptor = self.root/"identity.json"
        if descriptor.is_symlink():
            raise ValueError("FFT bank identity cannot be a symlink")
        if descriptor.is_file():
            saved = json.loads(descriptor.read_text())
            if saved["identity"]!=identity or saved["identity_sha256"]!=self.identity_sha256:
                raise ValueError("Existing FFT bank input, exact math, mode or ABI identity differs")
        else:
            if read_only or any(self.root.iterdir()):
                raise ValueError("Existing FFT bank has no complete scientific identity")
            atomic_json(descriptor,{"identity":identity,"identity_sha256":self.identity_sha256,
                                    "producer":consumer_identity})
        complete_path = self.root/"bank_complete.json"
        prior_completion = None
        if complete_path.is_symlink():
            raise ValueError("Complete FFT bank manifest cannot be a symlink")
        if complete_path.is_file():
            prior_completion = json.loads(complete_path.read_text())
            if (prior_completion.get("schema")!=FORMAT
                or prior_completion.get("identity_sha256")!=self.identity_sha256
                or prior_completion.get("q_count")!=space.nsectors):
                raise ValueError("Existing complete FFT bank manifest differs")
        if required_sha is not None:
            if prior_completion is None or file_hash(complete_path)!=required_sha:
                raise ValueError("FFT bank does not match its required complete archive manifest")
            if (prior_completion["q_order"]!=[list(q) for q in np.ndindex(space.shape[:2])]
                or len(prior_completion["packs"])!=space.nsectors):
                raise ValueError("Archive does not have the complete original ordered q coverage")
            for q in np.ndindex(space.shape[:2]):
                if any(not path.is_file() or path.is_symlink() for path in self._paths(q)):
                    raise FileNotFoundError(f"Missing or noncanonical required complete archive q {q}")
        intended = self.space.nsectors*(self.layout.payload_bytes+ARRAY_ARCHIVE_ALLOWANCE)
        missing_room = sum(not self._paths(q)[1].exists() for q in np.ndindex(space.shape[:2])) * (
            self.layout.payload_bytes + ARRAY_ARCHIVE_ALLOWANCE)
        if not read_only and shutil.disk_usage(self.root).free < DISK_RESERVE_BYTES+missing_room:
            raise OSError("Complete streamed FFT bank disk envelope crosses the configured floor")
        if not self.resident:
            self.admit("streamed_fft_one_block_setup",self.local_bound+(
                        len(self.layout.layer_unique)*self.space.local_size**2*16),estimate_basis={
                        "one_resident_q":True,"pack_payload_bytes_per_q":self.layout.payload_bytes,
                        "all_pack_bytes_upper":intended,"new_pack_bytes_upper":missing_room,
                        "read_only_bank":read_only})
        started = monotonic()
        hx,hy = (axis[1]-axis[0] for axis in space.axes[:2])
        backgrounds = None
        self.built_count = 0
        self.reopened_count = 0
        for index,q in enumerate(np.ndindex(space.shape[:2]),1):
            if self.resident and (index==1 or index%32==1):
                self._admit_remaining_resident_q()
            data,receipt = self._paths(q)
            freshly_written = None
            if not receipt.exists():
                if read_only or prior_completion is not None:
                    raise FileNotFoundError(f"Missing committed q {q} in an existing read-only or complete bank")
                self._quarantine_uncommitted(q,data)
                if backgrounds is None:
                    backgrounds = {key:dense_cell_matrix(space,(hx,hy,key[0]),key[1])
                                   for key in self.layout.layer_unique}
                q_started = monotonic()
                block = VerticalBlock(space,dtn,q,6,backgrounds,batch_layer_rhs=True,layer_keys=keys)
                arrays = self.layout.pack(block)
                q_built = monotonic()-q_started
                self.q_build_seconds += q_built
                freshly_written = self._write_pack(q,data,receipt,arrays,q_built)
                del block,arrays
                self.built_count += 1
            else:
                self.reopened_count += 1
            self._verify_pack(q,data,receipt,freshly_written=freshly_written,keep_pages=self.resident)
            if required_sha is not None:
                current = self.entries[q]["receipt"]
                qualified = prior_completion["packs"][index-1]
                if any(current[key]!=qualified[key] for key in ("q","filename","bytes","sha256")):
                    raise ValueError(f"Existing q={q} does not match its complete archive manifest")
            if self.resident or index<=4:
                measure_begin = monotonic()
                check = self._read_pack(q)
                decoded = monotonic()-measure_begin
                length = self.entries[q]["stat"][1]
                self._advise(data)
                if self.resident:
                    self.blocks[q] = check
                    self.resident_open_decode_seconds += decoded
                    self.resident_open_logical_bytes += length
                del check
                if index<=4:
                    self.calibration_read_seconds += decoded
                    self.calibration_read_bytes += length
                    if index==min(4,space.nsectors):
                        printout = self.evidence()["early_read_calibration"]
                        self.report("FFT archive first-pack read+decode calibration " + json.dumps(printout))
            if not self.resident:
                self.blocks[q] = FactorInventory(len(self.layout.layer_unique),len(self.layout.groups_active))
            if index==1 or index%16==0 or index==space.nsectors:
                storage = "Resident archive" if self.resident else "Streamed"
                self.report(f"{storage} FFT background q={q} ready ({index}/{space.nsectors})")
                self._sample()
                if not read_only:
                    atomic_json(self.root/"progress.json",self.evidence())
                self._publish("setup")
        del backgrounds
        self.wall_build = monotonic()-started
        inventory = [{k:self.entries[q]["receipt"][k] for k in ("q","filename","bytes","sha256")}
                     for q in self.entries]
        if prior_completion is not None and any((
            prior_completion["q_order"]!=[list(q) for q in self.entries],
            prior_completion["pack_bytes"]!=self.file_bytes,
            prior_completion["packs"]!=inventory,
        )):
            raise ValueError("Complete bank manifest and per-q qualification differ")
        if not read_only and prior_completion is None:
            atomic_json(complete_path,{
                "schema":FORMAT,"identity_sha256":self.identity_sha256,"q_count":len(self.entries),
                "q_order":[list(q) for q in self.entries],"pack_bytes":self.file_bytes,
                "packs":inventory,
                "build_receipt":self.evidence(),
            })
        if complete_path.is_file():
            self.bank_complete_sha256 = file_hash(complete_path)
        if required_sha is not None and self.bank_complete_sha256!=required_sha:
            raise ValueError("Complete archive manifest changed during read-only adoption")
        self._publish("setup_complete")

    def _admit_remaining_resident_q(self):
        # File pages and decode temporaries coexist for the current pack. The
        # callback checks live cgroup, task-tree and node-1 free memory again for
        # each prefix, including any file cache the kernel has not yet reclaimed.
        extra,basis = resident_decode_budget(self.layout,self.space.nsectors,self.space.size,len(self.blocks))
        self.admit("resident_fft_archive_remaining_decode",extra,estimate_basis=basis)

    def _publish(self,phase):
        if self.publish_receipt is not None:
            self.publish_receipt({"stage":phase,"cache_directory":str(self.root),**self.evidence()})

    def _paths(self,q):
        stem = f"q_{q[0]:04d}_{q[1]:04d}"
        return self.root/(stem+".npz"),self.root/(stem+".json")

    def _advise(self,path):
        self.cache_advice_total += 1
        self.cache_advice_success += int(retire_file_pages(path))

    def _sample(self):
        observed = cache_sample()
        for name,value in observed.items():
            self.largest_sample[name] = max(value,self.largest_sample.get(name,0))

    def _quarantine_uncommitted(self,q,data):
        """Preserve orphan data only if no committed receipt exists (exclusive task scope)."""
        pending = (data,data.with_suffix(".partial.npz"))
        for path in pending:
            if not path.exists() and not path.is_symlink():
                continue
            if path.is_symlink() or not path.is_file() or path.resolve().parent!=self.root:
                raise ValueError(f"Unexpected uncommitted FFT path {path}")
            grave = self.root/"incomplete_quarantine"
            grave.mkdir(exist_ok=True)
            if grave.resolve()!=grave:
                raise ValueError("Incomplete FFT archive quarantine escaped the bank")
            length = path.stat().st_size
            moved = grave/f"{path.name}.{uuid4().hex}"
            path.rename(moved)
            self.quarantined.append({"q":list(q),"filename":moved.name,"bytes":length})
            self._publish("uncommitted_factor_pack_quarantined")

    def _write_pack(self,q,data,receipt,arrays,q_built):
        ceiling = self.layout.payload_bytes+ARRAY_ARCHIVE_ALLOWANCE
        if shutil.disk_usage(self.root).free < DISK_RESERVE_BYTES+ceiling:
            raise OSError("Next streamed q factor pack crosses the configured disk floor")
        stop = data.with_suffix(".partial.npz")
        write_began = monotonic()
        with stop.open("xb") as stream:
            np.savez(stream,**arrays)
            stream.flush()
            os.fsync(stream.fileno())
        size = stop.stat().st_size
        if not self.layout.payload_bytes < size <= ceiling:
            raise ValueError("Unexpected exact FFT pack bytes")
        write_sync = monotonic()-write_began
        self.pack_write_seconds += write_sync
        began_hash = monotonic()
        digest = file_hash(stop)
        hash_seconds = monotonic()-began_hash
        self.pack_hash_seconds += hash_seconds
        os.replace(stop,data)
        atomic_json(receipt,{
            "schema":FORMAT,"q":list(q),"filename":data.name,"shape":[self.layout.size],
            "sha256":digest,"bytes":size,"payload_bytes":self.layout.payload_bytes,
            "identity_sha256":self.identity_sha256,"producer":self.consumer_identity,
            "numeric_block_seconds":q_built,"archive_write_sync_seconds":write_sync,
            "archive_hash_seconds":hash_seconds,
            "array_identities":{name:{"shape":list(shape),"dtype":dtype.str}
                                for name,(shape,dtype) in self.layout.expected.items()},
        })
        return digest, statistic(data)

    def _verify_pack(self,q,data,receipt,*,freshly_written,keep_pages=False):
        if (data.is_symlink() or receipt.is_symlink() or not data.is_file()
                or not receipt.is_file() or data.resolve().parent!=self.root
                or receipt.resolve().parent!=self.root):
            raise ValueError(f"Partial or escaped FFT q product {q}")
        item = json.loads(receipt.read_text())
        expected_arrays = {name:{"shape":list(shape),"dtype":dtype.str}
                           for name,(shape,dtype) in self.layout.expected.items()}
        stat = statistic(data)
        if (item["schema"]!=FORMAT or item["q"]!=list(q) or item["filename"]!=data.name
                or item["identity_sha256"]!=self.identity_sha256 or item["bytes"]!=stat[1]
                or item["payload_bytes"]!=self.layout.payload_bytes or item["shape"]!=[self.layout.size]
                or item["array_identities"]!=expected_arrays):
            raise ValueError(f"FFT q product metadata differs: {q}")
        if freshly_written is None:
            started = monotonic()
            observed_digest = file_hash(data)
            self.pack_hash_seconds += monotonic()-started
        else:
            observed_digest, written_stat = freshly_written
            if stat!=written_stat:
                raise ValueError(f"Fresh FFT q file identity changed: {q}")
        if observed_digest!=item["sha256"] or statistic(data)!=stat:
            raise ValueError(f"FFT q array bytes changed during qualification: {q}")
        if not keep_pages:
            self._advise(data)
        self.entries[q] = {"path":data,"stat":stat,"receipt":item}
        self.file_bytes += stat[1]

    def _read_pack(self,q):
        record = self.entries[q]
        path = record["path"]
        if statistic(path)!=record["stat"]:
            raise ValueError(f"Active FFT pack changed after content qualification: {q}")
        with np.load(path,allow_pickle=False) as pack:
            arrays = {name:pack[name] for name in pack.files}
        return self.layout.unpack(arrays)

    def solve(self,rhs):
        if self.resident:
            # Exact same q arrays and two-level solve as the normal in-memory inverse.
            # The parent still performs the original full physical residual correction.
            started = monotonic()
            solution = FFTBackgroundInverse.solve(self,rhs)
            self.resident_solve_seconds += monotonic()-started
            self.resident_solve_calls += 1
            return solution
        return self._apply(rhs,correct_in_q=False,return_initial=False)

    def solve_qwise(self,rhs,*,return_initial=False):
        """Solve then correct against the same uncondensed P in each decoded q."""
        if self.resident:
            raise ValueError("The resident archive uses the original full physical correction")
        return self._apply(rhs,correct_in_q=True,return_initial=return_initial)

    def _apply(self,rhs,*,correct_in_q,return_initial):
        if correct_in_q:
            from .cartesian_selected_sector_correction import selected_projected_background_action

        started = monotonic()
        workspace_vectors = 8 if return_initial else 6
        self.admit("streamed_fft_single_sweep",self.local_bound+workspace_vectors*16*self.space.size,
                   estimate_basis={"one_resident_q":True,"logical_sequential_read_bytes":self.file_bytes,
                                   "sweep":self.sweep_count+1,"same_q_correction":correct_in_q,
                                   "emit_uncorrected_solution":return_initial,
                                   "includes":"FFT vectors and a single decoded q factor"})
        sectors = self.space.to_sectors(rhs)
        initial = np.empty_like(sectors) if return_initial else None
        self.sweep_count += 1
        if correct_in_q:
            self.qwise_sweeps += 1
        counters = {"complete_q":0,"logical_bytes":0,"read_decode_seconds":0.,"initial_solve_seconds":0.,
                    "projected_P_seconds":0.,"correction_solve_seconds":0.}
        try:
            for index,q in enumerate(self.entries,1):
                began = monotonic()
                block = self._read_pack(q)
                loaded = monotonic()
                raw = block.solve(sectors[q])
                solved = monotonic()
                if initial is not None:
                    initial[q] = raw
                if correct_in_q:
                    operator = selected_projected_background_action(self.space,self.dtn,q,self.keys)
                    residual = sectors[q]-operator(raw)
                    projected = monotonic()
                    raw += block.solve(residual)
                    corrected = monotonic()
                    del operator,residual
                    self.q_projection_seconds += projected-solved
                    self.q_correction_solve_seconds += corrected-projected
                    counters["projected_P_seconds"] += projected-solved
                    counters["correction_solve_seconds"] += corrected-projected
                sectors[q] = raw
                del block,raw
                self._advise(self.entries[q]["path"])
                block_bytes = self.entries[q]["stat"][1]
                self.q_read_seconds += loaded-began
                self.q_solve_seconds += solved-loaded
                self.q_logical_read_bytes += block_bytes
                counters["complete_q"] = index
                counters["logical_bytes"] += block_bytes
                counters["read_decode_seconds"] += loaded-began
                counters["initial_solve_seconds"] += solved-loaded
                if index%32==0 or index==self.space.nsectors:
                    self._sample()
                if index==1 or index%64==0 or index==self.space.nsectors:
                    self.report(f"Streamed FFT sweep {self.sweep_count} q={q} applied "
                                f"({index}/{self.space.nsectors}) qwise_correction={correct_in_q}")
                    self._publish("sweep_in_progress")
            result = self.space.from_sectors(sectors)
            if initial is not None:
                return self.space.from_sectors(initial),result
            return result
        finally:
            elapsed = monotonic()-started
            self.sweep_seconds += elapsed
            if correct_in_q:
                self.last_qwise_sweep = {"sweep":self.sweep_count,"parent_seconds":elapsed,
                                         "uncorrected_output_emitted":return_initial,**counters}
            self._publish("sweep_closed")

    def evidence(self):
        measured_rate = (self.calibration_read_bytes/self.calibration_read_seconds
                         if self.calibration_read_seconds else None)
        all_archive_upper = self.space.nsectors*(self.layout.payload_bytes + ARRAY_ARCHIVE_ALLOWANCE)
        return {
            "schema":FORMAT,"identity_sha256":self.identity_sha256,"ready_q":len(self.entries),
            "built_q":self.built_count,"verified_reopened_q":self.reopened_count,
            "bank_complete_manifest_sha256":self.bank_complete_sha256,
            "uncommitted_quarantined":self.quarantined,
            "setup_parent_seconds":self.wall_build,"complete_pack_bytes":self.file_bytes,
            "q_numeric_build_seconds":self.q_build_seconds,"pack_write_sync_seconds":self.pack_write_seconds,
            "pack_content_hash_seconds":self.pack_hash_seconds,
            "early_read_calibration":{
                "first_packs_logical_bytes":self.calibration_read_bytes,
                "first_packs_read_and_array_decode_seconds":self.calibration_read_seconds,
                "observed_logical_bytes_per_second":measured_rate,
                "full_two_sweep_logical_read_bytes_upper":2*all_archive_upper,
                "derived_two_sweep_read_seconds_at_initial_sample_rate":
                    (2*all_archive_upper/measured_rate if measured_rate else None),
                "scope":"first actual packs, logical bytes and file-cache-dependent read plus decode",
            },
            "payload_bytes_per_q":self.layout.payload_bytes,
            "storage_mode":"resident_reopened_archive" if self.resident else "streamed",
            "max_live_factor_q":len(self.blocks) if self.resident else 1,
            "resident_numeric_array_payload_bytes":len(self.blocks)*self.layout.payload_bytes if self.resident else 0,
            "resident_open_decoded_logical_bytes":self.resident_open_logical_bytes,
            "resident_open_read_decode_seconds":self.resident_open_decode_seconds,
            "resident_solve_calls":self.resident_solve_calls,
            "resident_solve_seconds":self.resident_solve_seconds,
            "sweeps":self.sweep_count,"sweeps_parent_seconds":self.sweep_seconds,
            "logical_pack_read_bytes":self.q_logical_read_bytes,"q_read_decode_seconds":self.q_read_seconds,
            "q_solve_seconds":self.q_solve_seconds,"qwise_sweeps":self.qwise_sweeps,
            "qwise_projection_seconds":self.q_projection_seconds,
            "qwise_correction_solve_seconds":self.q_correction_solve_seconds,
            "last_qwise_sweep":self.last_qwise_sweep,
            "file_cache_advice_accepted":self.cache_advice_success,
            "file_cache_advice_calls":self.cache_advice_total,"actual_cache_and_memory_high_samples":self.largest_sample,
        }
