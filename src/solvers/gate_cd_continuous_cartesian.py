"""Exact affine-sided material boxes for the original continuous Gate-CD geometry."""

from dataclasses import dataclass
from itertools import product

import numpy as np

from .cartesian_nedelec import CartesianNedelec, gauss, tensor_apply, values


@dataclass(frozen=True)
class LinearBox:
    """Rectangular section whose sides are affine functions of physical z."""

    name: str
    material: str
    z: tuple
    bottom: tuple
    top: tuple
    epsilon: complex

    def at(self, height):
        return np.asarray(self.bottom) + ((height-self.z[0])/(self.z[1]-self.z[0])) * (
            np.asarray(self.top)-np.asarray(self.bottom))


def gate_cd_regions(materials):
    """Original 23 physical region labels, including Air, in [0,50]²."""
    output = []
    full = (0.,50.)
    gate, inner, fin = (16.5,33.5),(18.5,31.5),(20.,30.)

    def box(name, mat, z, x, y, *, x_top=None, y_top=None):
        output.append(LinearBox(name, mat, z, (x,y),
                                (x if x_top is None else x_top, y if y_top is None else y_top),
                                materials[mat]))

    box("Si_substrate","Si",(-10.,0.),full,full)
    box("Si_Fin0","Si",(0.,50.),full,(15.,35.),y_top=fin)
    box("STI_SiO2","SiO2",(0.,50.),full,(0.,15.),y_top=(0.,20.))
    box("STI_SiO2","SiO2",(0.,50.),full,(35.,50.),y_top=(30.,50.))
    z_planes = (50.,55.,63.,70.,78.,85.,93.,100.,108.,127.,135.,142.,150.,157.,165.,172.,180.)
    stack = [(f"Fin{i}", "Si" if i % 2 else "SiGe") for i in range(1,9)]
    stack += [("MDI","SiO2")]
    stack += [(f"Fin{i}", "SiGe" if i % 2 else "Si") for i in range(9,16)]
    for (lo,hi),(name,mat) in zip(zip(z_planes,z_planes[1:]),stack,strict=True):
        box(name,mat,(lo,hi),gate,fin)
    for y in ((0.,20.),(30.,50.)):
        box("Si_poly","Si_poly",(50.,180.),inner,y)
        for x in ((gate[0],inner[0]),(inner[1],gate[1])):
            box("SiN","SiN",(50.,180.),x,y)
    box("Si_poly","Si_poly",(180.,190.),inner,full)
    for x in ((gate[0],inner[0]),(inner[1],gate[1])):
        box("SiN","SiN",(180.,190.),x,full)
    box("SiN","SiN",(190.,200.),gate,full)
    g228=(25.-(17.-7.*28/30)/2,25.+(17.-7.*28/30)/2)
    box("Gate_SiO2","SiO2",(200.,228.),inner,full,x_top=(22.,28.))
    box("SiN","SiN",(200.,228.),(gate[0],inner[0]),full,x_top=(g228[0],22.))
    box("SiN","SiN",(200.,228.),(inner[1],gate[1]),full,x_top=(28.,g228[1]))
    box("SiN","SiN",(228.,230.),g228,full,x_top=(20.,30.))
    return tuple(output)



def exact_layer_profile(axes, indices):
    """Physical volume fractions and permittivity of each horizontal slab."""
    regions = gate_cd_regions({name: n*n for name, n in indices.items()})
    area = (axes[0][-1]-axes[0][0])*(axes[1][-1]-axes[1][0])
    if area != 2500.:
        raise ValueError("Continuous gate-CD layer averaging is defined for the original cell")
    layers = []
    for lo, hi in zip(axes[2][:-1], axes[2][1:]):
        by_material = {}
        measure = area*(hi-lo)
        for region in regions:
            a, b = max(lo, region.z[0]), min(hi, region.z[1])
            if a < b:
                volume = cut_volume(((a,b), region.at(a), region.at(b)))
                by_material[region.material] = by_material.get(region.material, 0.) + volume
        by_material["Air"] = measure - sum(by_material.values())
        if any(not np.isfinite(v) or v < 0. for v in by_material.values()):
            raise ArithmeticError("Continuous materials overlap or have a negative slab measure")
        fractions = {name: float(volume/measure) for name, volume in sorted(by_material.items())}
        epsilon = sum(indices[name]**2*fraction for name, fraction in fractions.items())
        layers.append((float(hi-lo), epsilon, fractions))
    return tuple(layers)

def cell_cuts(region, origin, widths):
    """Split a true cut at every crossing of an affine side and a cell edge."""
    end = tuple(a+h for a,h in zip(origin,widths))
    z0,z1=max(origin[2],region.z[0]),min(end[2],region.z[1])
    if z0>=z1:
        return ()
    old, new = region.at(z0), region.at(z1)
    pieces={z0,z1}
    for axis,side in product(range(2),range(2)):
        a,b=old[axis,side],new[axis,side]
        if a != b:
            for border in (origin[axis],end[axis]):
                if min(a,b)<border<max(a,b):
                    pieces.add(float(z0+(z1-z0)*(border-a)/(b-a)))
    cuts=[]
    pieces=sorted(pieces)
    for a,b in zip(pieces,pieces[1:]):
        lo,hi=[],[]
        valid=True
        for end_z,out in ((a,lo),(b,hi)):
            section=region.at(end_z)
            for axis in range(2):
                lower=max(origin[axis],section[axis,0])-origin[axis]
                upper=min(end[axis],section[axis,1])-origin[axis]
                scale=max(1.,abs(origin[axis]),abs(end[axis]))
                if lower > upper+8*np.finfo(float).eps*scale:
                    valid=False
                out.append((lower,max(lower,upper)))
        if valid and all(a1-a0+b1-b0>0 for (a0,a1),(b0,b1) in zip(lo,hi)):
            cuts.append(((a-origin[2],b-origin[2]),tuple(lo),tuple(hi)))
    return cuts


def cut_volume(cut):
    z,lower,upper=cut
    x0,y0=(hi-lo for lo,hi in lower)
    x1,y1=(hi-lo for lo,hi in upper)
    return (z[1]-z[0])*(x0*y0+(x0*(y1-y0)+y0*(x1-x0))/2+(x1-x0)*(y1-y0)/3)


class ContinuousGateCd(CartesianNedelec):
    """Regular p6 mesh with exact integration of the original affine taper regions."""

    def __init__(self, axes, degree, kxy, *, indices, k0, audit=None):
        self.regions=gate_cd_regions({mat:n*n for mat,n in indices.items()})
        self.ambient=indices["Air"]**2
        self.taper_cells={}
        self.region_volumes={}
        self.quadrature_packets={}
        super().__init__(axes,degree,kxy,materials=(),eps_air=self.ambient,k0=k0)
        measure=float(np.prod([axis[-1]-axis[0] for axis in self.axes]))
        assigned=sum(self.region_volumes.values())
        # Each continuous box is mutually disjoint, and cut_volume restores
        # its analytic integral over the complete physical cell subdivision.
        exact={}
        for region in self.regions:
            analytic=cut_volume((region.z,region.bottom,region.top))
            exact[region.name]=exact.get(region.name,0.)+analytic
        if not all(abs(self.region_volumes[n]-v)<=1e-9*max(v,1.) for n,v in exact.items()):
            raise ArithmeticError("The exact continuous material volumes did not close")
        self.region_volumes["Air"]=measure-assigned
        self.material_fractions={name:value/measure for name,value in self.region_volumes.items()}
        eps_by_name={region.name:region.epsilon for region in self.regions}
        eps_by_name["Air"]=self.ambient
        self.background_epsilon=sum(self.material_fractions[n]*eps for n,eps in eps_by_name.items())
        self.taper_groups=tuple((widths,tuple(cells),cut,epsilon)
                                for (widths,cut,epsilon),cells in self.taper_cells.items())
        self.taper_cells.clear()
        if audit is not None:
            audit({"finite_element_cell_count":int(np.prod(self.shape)),
                   "continuous_material_region_names":sorted(self.region_volumes),
                   "material_volume_nm3":self.region_volumes,
                   "volume_group_count":len(self.groups),
                   "affine_sides_group_count":len(self.taper_groups),
                   "affine_pieces_count":sum(len(g[1]) for g in self.taper_groups)})

    def cell_material(self, cell):
        origin=tuple(axis[i] for axis,i in zip(self.axes,cell))
        widths=tuple(axis[i+1]-axis[i] for axis,i in zip(self.axes,cell))
        rectangles=[]
        base=self.eps_air
        for region in self.regions:
            for cut in cell_cuts(region,origin,widths):
                volume=cut_volume(cut)
                self.region_volumes[region.name]=self.region_volumes.get(region.name,0.)+volume
                contrast=region.epsilon-self.eps_air
                z,lower,upper=cut
                if lower==upper:
                    bounds=(*lower,z)
                    if all(a==0. and b==h for (a,b),h in zip(bounds,widths)):
                        base=region.epsilon
                    else:
                        rectangles.append((bounds,contrast))
                else:
                    self.taper_cells.setdefault((widths,cut,contrast),[]).append(
                        np.ravel_multi_index(cell,self.shape))
        return widths,base,tuple(rectangles)

    def apply_tapers(self, source, result, *, independent=False):
        # Affine sided cross-sections integrate polynomial products of degree
        # at most 2p + (2p+1) along z for this geometry. p6 uses degree 25.
        quadrature=max(2*self.degree+1,11)+(3 if independent else 0)
        points,weights=gauss(quadrature)
        for widths,cells,cut,delta in self.taper_groups:
            ids=self.indices[list(cells)]
            phase=self.phases[list(cells)]
            gathered=phase*source[ids]
            local=np.zeros_like(gathered)
            for comp,(shape,rows) in enumerate(zip(self.local_shapes,self.component_slices)):
                cache_key=(widths,cut,comp,quadrature)
                if cache_key not in self.quadrature_packets:
                    self.quadrature_packets[cache_key]=self._cut_tables(widths,cut,comp,points,weights)
                matrices,z_values,z_weight=self.quadrature_packets[cache_key]
                coeff=gathered[:,rows].reshape(-1,*shape)
                plane=np.einsum("bijk,qk->bqij",coeff,z_values,optimize=True)
                if independent:
                    vx,xw,vy,yw=matrices
                    eval_plane=vx[None]@plane@vy[None].transpose(0,1,3,2)
                    eval_plane=eval_plane*xw[None,:,:,None]*yw[None,:,None,:]
                    projected=vx[None].transpose(0,1,3,2)@eval_plane@vy[None]
                else:
                    gx,gy=matrices
                    projected=gx[None]@plane@gy[None].transpose(0,1,3,2)
                block=np.einsum("bqij,qk,q->bijk",projected,z_values,z_weight,optimize=True)
                local[:,rows]+=-self.k0**2*delta*block.reshape(len(gathered),-1)
            np.add.at(result,ids,phase.conj()*local)
        return result

    def _cut_tables(self,widths,cut,comp,points,weights):
        z,lower,upper=cut
        reference_points=(z[0]+(z[1]-z[0])*points)/widths[2]
        z_values=values(self.degree,comp==2,reference_points)
        sides=np.asarray(lower)[None]+points[:,None,None]*(np.asarray(upper)-np.asarray(lower))
        tables=[]
        for axis in (0,1):
            a,b=sides[:,axis,:].T
            nodes=(a[:,None]+(b-a)[:,None]*points[None])/widths[axis]
            axis_values=values(self.degree,comp==axis,nodes.ravel()).reshape(
                len(points),len(points),-1)
            axis_weights=(b-a)[:,None]*weights[None]
            if len(points)==max(2*self.degree+1,11):
                gram=axis_values.transpose(0,2,1)@(axis_weights[:,:,None]*axis_values)
                tables.append(gram)
            else:
                tables.extend((axis_values,axis_weights))
        return tables,z_values,(z[1]-z[0])*weights

    def volume_apply(self,source,epsilon=None):
        result=super().volume_apply(source,epsilon=epsilon)
        if epsilon is None:
            self.apply_tapers(source,result)
        return result

    def check_action(self,source):
        from .cartesian_fft_pilot import quadrature_apply
        return self.apply_tapers(source,quadrature_apply(self,source),independent=True)

    def volume_absorption(self, field, incident_power):
        """Integrate loss in bounded batches on the exact continuous regions."""
        absorption = {}
        points, weights = gauss(max(2*self.degree+2, 12))
        packets = {}
        pending = {}
        batch = 48

        def accumulate(widths, cut, cells):
            local = self.phases[cells]*field[self.indices[cells]]
            loss = 0.
            for comp, (shape, rows) in enumerate(zip(self.local_shapes, self.component_slices)):
                key = widths, cut, comp
                if key not in packets:
                    packets[key] = self._cut_tables(widths, cut, comp, points, weights)
                (vx, xw, vy, yw), z_values, z_weight = packets[key]
                plane = np.einsum("bijk,qk->bqij", local[:, rows].reshape(-1, *shape),
                                  z_values, optimize=True)
                electric = vx[None]@plane@vy[None].transpose(0, 1, 3, 2)
                weight = xw[:, :, None]*yw[:, None, :]*z_weight[:, None, None]
                loss += float(np.sum(abs(electric)**2*weight))
            return loss

        for region in self.regions:
            if region.epsilon.imag == 0.:
                continue
            lows = (*np.minimum(region.bottom, region.top)[:, 0], region.z[0])
            highs = (*np.maximum(region.bottom, region.top)[:, 1], region.z[1])
            ranges = [range(np.searchsorted(a, lo, side="right")-1,
                            np.searchsorted(a, hi, side="left"))
                      for a, lo, hi in zip(self.axes, lows, highs)]
            loss = 0.
            for cell in product(*ranges):
                origin = tuple(a[i] for a, i in zip(self.axes, cell))
                widths = tuple(a[i+1]-a[i] for a, i in zip(self.axes, cell))
                for cut in cell_cuts(region, origin, widths):
                    key = widths, cut
                    cells = pending.setdefault(key, [])
                    cells.append(np.ravel_multi_index(cell, self.shape))
                    if len(cells) == batch:
                        loss += accumulate(*key, cells)
                        cells.clear()
            for key, cells in pending.items():
                if cells:
                    loss += accumulate(*key, cells)
            pending.clear()
            absorption[region.name] = absorption.get(region.name, 0.) + (
                .5*self.k0*region.epsilon.imag*loss/incident_power)
        return absorption
