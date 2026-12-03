"""Create small illustrative two-chain helix-like coordinates (NOT a real protein)."""
import math
from pathlib import Path
p = Path(__file__).parent
lines = [
    'HEADER    SYNTHETIC TOY HOMODIMER -- NOT A PHYSICAL MODEL',
    'TITLE     HANA RESTRAINT STUDIO DEMONSTRATION ONLY',
    'HELIX    1 H1  ALA A    1  ALA A   20  1                                  20',
    'HELIX    2 H2  ALA B    1  ALA B   20  1                                  20',
]
serial = 1
for chain in 'AB':
    for resid in range(1, 21):
        t = resid * 2 * math.pi / 3.6
        if chain == 'A':
            ca = [-4.9 + 1.8*math.cos(t), 1.8*math.sin(t), 1.50*resid]
        else:
            ca = [4.9 - 1.8*math.cos(t), -1.8*math.sin(t), 1.50*(21-resid)]
        # These are intentionally approximate visual proxy coordinates.
        for name, dx, dy, dz in [('N', -0.4, -0.9, -0.6), ('CA', 0,0,0), ('C', 0.6,0.8,0.5), ('O', 1.3,0.8,0.3), ('CB', 0,1.35,0.5)]:
            x,y,z = ca[0]+dx, ca[1]+dy, ca[2]+dz
            lines.append(f'ATOM  {serial:5d} {name:<4s} ALA {chain}{resid:4d}    {x:8.3f}{y:8.3f}{z:8.3f}{1.00:6.2f}{12.00:6.2f}          {name[0]:>2s}')
            serial += 1
    lines.append('TER')
lines.append('END')
(p/'sample_structure.pdb').write_text('\n'.join(lines)+'\n')
(p/'sample_restraints.tbl').write_text('''! Synthetic toy contacts; not from experimental NMR.
assign (segid A and resid 4 and name CA) (segid B and resid 17 and name CA) 8.5 0.4 0.4
assign (segid A and resid 8 and name CA) (segid B and resid 13 and name CA) 8.0 0.4 0.6
assign (segid A and resid 12 and name CA) (segid B and resid 9 and name CA) 8.5 0.4 0.4
assign (segid A and resid 16 and name CA) (segid B and resid 5 and name CA) 8.0 0.4 0.4
''')
print('Demo files created')
