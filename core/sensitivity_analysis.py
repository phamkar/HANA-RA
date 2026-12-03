"""Geometric sensitivity of the monomer placement to interchain restraints.

THIS IS NOT A STRUCTURE CALCULATION.  Preserved from the original prototype
and generalised to ambiguous / multi-atom restraints:

* Both monomers are kept rigid.  Only the pose (rotation + translation) of
  the *mobile* chain relative to the *anchor* chain is adjusted.
* The objective is least squares over (a) square-well violations of active,
  resolvable restraints that join the two chains, scaled by the restraint's
  tolerance; (b) a soft repulsion between interchain heavy atoms closer than
  3.3 Angstrom; (c) a prior keeping the pose near the starting model.
* No force field, no internal flexibility, no C2 symmetry, no simulated
  annealing, no Xplor-NIH.  A pose from here is an *approximate geometric
  preview*; only a HANA/Xplor-NIH recalculation produces a structure.
* A change in geometric fit is not evidence that a restraint is right or
  wrong, or that removing it improves accuracy.
"""
from __future__ import annotations

import numpy as np

from . import restraint_analysis as ra
from .structure_loader import transform_pdb_text

PREVIEW_REMARKS = (
    'HANA RESTRAINT STUDIO - APPROXIMATE RIGID-BODY GEOMETRIC PREVIEW',
    'NOT AN XPLOR-NIH / HANA CALCULATED STRUCTURE. DO NOT DEPOSIT OR REPORT',
    'AS A MODEL. ONLY THE MOBILE CHAIN WAS ROTATED/TRANSLATED AS A RIGID BODY.',
)


def _rotation(rotvec):
    from scipy.spatial.transform import Rotation
    return Rotation.from_rotvec(rotvec).as_matrix()


class _Problem:
    """Vectorised restraint terms for one restraint subset."""

    def __init__(self, st, terms, anchor, mobile, repulsion_cutoff=3.3):
        self.st = st
        self.anchor, self.mobile = anchor, mobile
        self.mobile_mask = st.chain == mobile
        I, J, seg = [], [], []
        copy_owner, lows, highs, sigmas = [], [], [], []
        cid = 0
        for k, (r, e) in enumerate(terms):
            for c in e.copies:
                for a, b in c.pairs:
                    aa, bb = np.meshgrid(a, b, indexing='ij')
                    keep = aa.ravel() != bb.ravel()
                    I.append(aa.ravel()[keep])
                    J.append(bb.ravel()[keep])
                    seg.append(np.full(int(keep.sum()), cid))
                copy_owner.append(k)
                cid += 1
            lows.append(r.lower)
            highs.append(r.upper)
            sigmas.append(max(0.35, (r.dminus + r.dplus) / 2.0))
        self.n_terms = len(terms)
        self.I = np.concatenate(I) if I else np.zeros(0, int)
        self.J = np.concatenate(J) if J else np.zeros(0, int)
        self.seg = np.concatenate(seg) if seg else np.zeros(0, int)
        self.n_copies = cid
        self.copy_owner = np.asarray(copy_owner, dtype=int)
        self.low = np.asarray(lows, float)
        self.high = np.asarray(highs, float)
        self.sigma = np.asarray(sigmas, float)
        heavy = st.heavy_mask()
        A = np.flatnonzero((st.chain == anchor) & heavy)
        B = np.flatnonzero(self.mobile_mask & heavy)
        self.center = st.xyz[B].mean(axis=0) if len(B) else np.zeros(3)
        self.cutoff = repulsion_cutoff
        self.pA = self.pB = np.zeros((0, 3))
        if len(A) and len(B):
            from scipy.spatial import cKDTree
            sp = cKDTree(st.xyz[A]).sparse_distance_matrix(
                cKDTree(st.xyz[B]), 14.0, output_type='ndarray')
            if len(sp):
                keep = np.argsort(sp['v'], kind='stable')[:2500]
                self.pA = st.xyz[A[sp['i'][keep]]]
                self.pB = st.xyz[B[sp['j'][keep]]]

    def coords(self, R, t, idx):
        x = self.st.xyz[idx].copy()
        m = self.mobile_mask[idx]
        x[m] = (x[m] - self.center) @ R.T + self.center + t
        return x

    def term_violations(self, R, t):
        if not self.n_terms:
            return np.zeros(0), np.zeros(0)
        P = self.coords(R, t, self.I)
        Q = self.coords(R, t, self.J)
        d = np.maximum(np.linalg.norm(P - Q, axis=1), 1e-3)
        s = np.bincount(self.seg, weights=d ** -6.0, minlength=self.n_copies)
        r = np.where(s > 0, s, np.inf) ** (-1.0 / 6.0)
        v_copy = np.maximum(0.0, np.maximum(self.low[self.copy_owner] - r,
                                            r - self.high[self.copy_owner]))
        viol = np.zeros(self.n_terms)
        np.maximum.at(viol, self.copy_owner, v_copy)
        dist = np.zeros(self.n_terms)
        np.maximum.at(dist, self.copy_owner, r)
        return viol, dist

    def residual(self, x, pos_scale, ang_scale):
        R = _rotation(x[:3])
        t = x[3:]
        viol, _ = self.term_violations(R, t)
        pen = viol / self.sigma if self.n_terms else np.zeros(0)
        if len(self.pA):
            nb = (self.pB - self.center) @ R.T + self.center + t
            dc = np.linalg.norm(self.pA - nb, axis=1)
            clash = 1.25 * np.maximum(0.0, self.cutoff - dc)
        else:
            clash = np.zeros(0)
        return np.concatenate((pen, clash, t / pos_scale, x[:3] / ang_scale))


def interchain_terms(session, restraints=None, anchor=None, mobile=None):
    """Active, resolvable, non-duplicate restraints that join the two chains."""
    if anchor is None:
        anchor, mobile = session.chain_pair()
    st = session.structure
    out = []
    pool = restraints if restraints is not None else session.counted()
    for r, e in pool:
        if not r.enabled or r.removed or r.duplicate_of or e is None or not e.resolvable:
            continue
        if r.kind != 'distance':
            continue
        joins = False
        for c in e.copies:
            for a, b in c.pairs:
                ca, cb = set(st.chain[a]), set(st.chain[b])
                if (anchor in ca and mobile in cb) or (mobile in ca and anchor in cb):
                    joins = True
        if joins:
            out.append((r, e))
    return out


def fit(session, terms, anchor, mobile, position_anchor=1.8, angle_anchor_deg=12.0,
        repulsion_cutoff=3.3):
    """Rigid-body pose of *mobile* for restraint *terms*.  Returns a dict."""
    from scipy.optimize import least_squares
    prob = _Problem(session.structure, terms, anchor, mobile, repulsion_cutoff)
    if not terms:
        return {'R': np.eye(3), 't': np.zeros(3), 'center': prob.center,
                'used': 0, 'rotation_deg': 0.0, 'translation_A': 0.0,
                'problem': prob,
                'note': 'No resolvable active interchain restraints; the '
                        'starting pose is kept.'}
    pos_scale = max(0.1, float(position_anchor))
    ang_scale = np.deg2rad(max(1.0, float(angle_anchor_deg)))
    res = least_squares(prob.residual, np.zeros(6), args=(pos_scale, ang_scale),
                        max_nfev=80,
                        bounds=(np.array([-0.85] * 3 + [-6.0] * 3),
                                np.array([0.85] * 3 + [6.0] * 3)),
                        ftol=1e-5, xtol=1e-5, gtol=1e-5)
    R = _rotation(res.x[:3])
    return {'R': R, 't': res.x[3:], 'center': prob.center, 'used': len(terms),
            'rotation_deg': float(np.rad2deg(np.linalg.norm(res.x[:3]))),
            'translation_A': float(np.linalg.norm(res.x[3:])), 'problem': prob,
            'note': 'Approximate rigid-body pose; not an Xplor-NIH recalculation.'}


def moved_xyz(session, pose, mobile):
    st = session.structure
    x = st.xyz.copy()
    if pose.get('used') == 0:
        return x
    m = st.chain == mobile
    x[m] = (x[m] - pose['center']) @ pose['R'].T + pose['center'] + pose['t']
    return x


def mobile_ca_rmsd(session, pose1, pose2, mobile):
    st = session.structure
    m = (st.chain == mobile) & (st.name == 'CA')
    if not m.any():
        m = st.chain == mobile
    p = st.xyz[m]
    a = (p - pose1['center']) @ pose1['R'].T + pose1['center'] + pose1['t']
    b = (p - pose2['center']) @ pose2['R'].T + pose2['center'] + pose2['t']
    return float(np.sqrt(np.mean(np.sum((a - b) ** 2, axis=1))))


def identity_pose(session, mobile):
    st = session.structure
    m = st.chain == mobile
    c = st.xyz[m].mean(axis=0) if m.any() else np.zeros(3)
    return {'R': np.eye(3), 't': np.zeros(3), 'center': c}


def preview(session, anchor=None, mobile=None, **kw):
    """(pdb_text, info, xyz) of the rigid-body preview for the current set."""
    if anchor is None:
        anchor, mobile = session.chain_pair()
    if anchor is None or mobile is None:
        raise ValueError('the structure needs two chains for a rigid-body preview')
    terms = interchain_terms(session, anchor=anchor, mobile=mobile)
    pose = fit(session, terms, anchor, mobile, **kw)
    xyz = moved_xyz(session, pose, mobile)
    with open(session.structure_path, encoding='utf-8', errors='replace') as fh:
        text = fh.read()
    from .structure_loader import first_model_text
    remarks = list(PREVIEW_REMARKS) + [
        f'SOURCE MODEL: {session.structure_path}',
        f'MOBILE CHAIN {mobile} ROTATED {pose["rotation_deg"]:.2f} DEG, '
        f'TRANSLATED {pose["translation_A"]:.2f} A; {pose["used"]} RESTRAINTS USED']
    pdb = transform_pdb_text(first_model_text(text), mobile, pose['R'],
                             pose['center'], pose['t'], remarks)
    start = identity_pose(session, mobile)
    pose['mobile_ca_shift'] = mobile_ca_rmsd(session, start, pose, mobile)
    pose.pop('problem', None)
    return pdb, pose, xyz


def compare_sets(session, anchor=None, mobile=None, **kw):
    """Fit with the as-loaded restraints and with the edited set; how far the
    two geometric fits place the mobile chain apart."""
    from .session import _OriginalView
    if anchor is None:
        anchor, mobile = session.chain_pair()
    current = interchain_terms(session, anchor=anchor, mobile=mobile)
    orig_pool = []
    for r in session.restraints.items:
        if r.added or r.duplicate_of:
            continue
        o = _OriginalView(r)
        e = session.results.get(r.uid) if o.text == r.text else session.evaluator.evaluate(o)
        orig_pool.append((o, e))
    original = interchain_terms(session, restraints=orig_pool, anchor=anchor, mobile=mobile)
    p0 = fit(session, original, anchor, mobile, **kw)
    p1 = fit(session, current, anchor, mobile, **kw)
    return {'original_used': len(original), 'modified_used': len(current),
            'original_shift': mobile_ca_rmsd(session, identity_pose(session, mobile), p0, mobile),
            'modified_shift': mobile_ca_rmsd(session, identity_pose(session, mobile), p1, mobile),
            'between_fits': mobile_ca_rmsd(session, p0, p1, mobile)}


def leave_one_out(session, max_terms=30, anchor=None, mobile=None,
                  progress=None, cancelled=None, **kw):
    """Re-fit without each interchain restraint in turn.

    Columns per left-out restraint: the pose change it causes (mobile-chain
    C-alpha RMSD between the fit with all restraints and the fit without it),
    its held-out distance/violation in the fit without it, and the change in
    the summed violation of the remaining restraints.
    """
    if anchor is None:
        anchor, mobile = session.chain_pair()
    terms = interchain_terms(session, anchor=anchor, mobile=mobile)
    if not terms:
        return [], {'used': 0, 'note': 'no active interchain restraints'}
    # most violated first, then by restraint id
    terms.sort(key=lambda re_: (-(re_[1].violation or 0), re_[0].uid))
    screened = terms[:max(1, int(max_terms))] if max_terms else terms
    base = fit(session, terms, anchor, mobile, **kw)
    bprob = base['problem']
    bviol, _ = bprob.term_violations(base['R'], base['t'])
    rows = []
    for k, (r, e) in enumerate(screened):
        if cancelled and cancelled():
            break
        if progress:
            progress(k, len(screened), r.uid)
        rest = [t for t in terms if t[0] is not r]
        pose = fit(session, rest, anchor, mobile, **kw)
        held = _Problem(session.structure, [(r, e)], anchor, mobile)
        hv, hd = held.term_violations(pose['R'], pose['t'])
        others = [i for i in range(len(terms)) if i != k]
        pv, _ = pose['problem'].term_violations(pose['R'], pose['t']) if rest else (np.zeros(0), None)
        rows.append({
            'uid': r.uid, 'source': r.source_name,
            'interval': f'{r.lower:.2f}-{r.upper:.2f}',
            'distance_model': e.distance,
            'violation_model': e.violation,
            'pose_change_A': mobile_ca_rmsd(session, base, pose, mobile),
            'held_out_distance': float(hd[0]) if len(hd) else None,
            'held_out_violation': float(hv[0]) if len(hv) else None,
            'fit_violation_with': float(bviol[k]) if len(bviol) else None,
            'others_sum_change': float(pv.sum() - bviol[others].sum()) if len(pv) else 0.0,
        })
    if progress:
        progress(len(screened), len(screened), '')
    rows.sort(key=lambda x: -x['pose_change_A'])
    info = {'used': len(terms), 'screened': len(rows),
            'base_rotation_deg': base['rotation_deg'],
            'base_translation_A': base['translation_A']}
    return rows, info
