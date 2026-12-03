<div align="center">

<img src="../HANA_GUI/Scripts/hana_logo.png" alt="HANA logo" width="110">

# HANA-RA | HANA Restraint Analyzer

*Interactive NMR distance restraint analysis for protein homodimer structures*

![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-9BC8EF)
![GUI: PySide6](https://img.shields.io/badge/GUI-PySide6-9BC8EF)
![License: MIT](https://img.shields.io/badge/license-MIT-9BC8EF)

</div>

HANA-RA is a desktop application for examining the NMR distance restraints behind a
homodimer structure calculated by [HANA](../README.md). It loads the final model
and its Xplor-NIH restraint tables, and shows in PyMOL which restraints the
structure satisfies and which it violates. You can add, edit and disable
restraints, then export new `.tbl` files for the next HANA calculation.

> In the code and in its window title, HANA-RA is called **HANA Restraint Studio**.
> It lives in the `HANA_Restraint_Studio/` folder of the
> [HANA repository](https://github.com/pokynmr/HANA).

---

## Contents

- [🧬 Overview](#overview)
- [Key features](#key-features)
- [⚙️ Getting started](#getting-started)
- [🔬 Usage](#usage)
- [Example workflow](#example-workflow)
- [Repository structure](#repository-structure)
- [Scientific considerations](#scientific-considerations)
- [Troubleshooting](#troubleshooting)
- [Contributing](#contributing) · [License](#license) · [Acknowledgments](#acknowledgments)

---

<a id="overview"></a>

## 🧬 Overview

**The problem.** The two chains of a homodimer are chemically identical. An NOE
between residue 15 and residue 42 looks the same in the spectrum whether both
protons are in one chain or one is in each, across the interface. Interfacial
restraints are therefore often ambiguous, and HANA proposes and refines them
cycle by cycle. After a calculation, researchers need to see which restraints
the final structure honours, where it departs from them, and how the interface
is supported.

**What HANA-RA does.** It turns a finished HANA job folder into an interactive
view of that evidence:

- **Finds the data.** It locates the final structure and the restraint tables
  automatically.
- **Measures every restraint** against the loaded structure. Ambiguous `or`
  assignments and multi-atom selections are evaluated the way Xplor-NIH
  evaluates them.
- **Separates intra-chain from interchain restraints**, so the interface can
  be inspected on its own.
- **Lets you change restraints and export them safely**, ready for another
  HANA run.

**Where it fits.** HANA calculates structures; HANA-RA helps you understand
and revise the restraints behind them. It reads HANA's outputs and writes files
HANA can read back in.

---

## Key features

All of the following are implemented and covered by the test suite in `tests/`.

| | Feature |
|---|---|
| 📂 | **Automatic file detection.** It reads HANA's job layout: `HANA_Best_Results/HANA_Final_Model.pdb`, the ranked models, the inputs and the production-cycle tables. Restraint tables are classified **by content** (NOE, interface, hydrogen bond, Cα, dihedral, RDC); classifications it can't be sure of are marked so you can correct them. |
| 🧾 | **Xplor-NIH parser.** It reads multiline `assign` statements, comments, any case and abbreviation, wildcards and ambiguous `or` assignments. Nothing is discarded: records it cannot read are kept and reported. |
| 🖥️ | **Desktop GUI (PySide6).** Resizable panels, a sortable and filterable restraint table, and HANA's colour theme. |
| 🔬 | **PyMOL visualization.** A synchronised PyMOL window shows the dimer, with chain A in pastel blue and chain B in coral. Restraint lines are coloured by status, and selecting a restraint highlights its atoms. |
| 📏 | **Violation analysis.** Distances, violations, and interchain versus intra-chain restraints, with summary statistics comparing your edits against the restraints as loaded. |
| ✏️ | **Restraint editing.** Add, edit (as fields or as Xplor-NIH text), disable, restore, undo/redo and reset. PyMOL updates as you edit. |
| 💾 | **Export.** Writes new Xplor-NIH `.tbl` files (`noe_modified.tbl`, `_v2`, …) with validation, a self-check, and a JSON/CSV record of every change. Originals are never overwritten. |
| 📐 | **Approximate geometric sensitivity.** A rigid-body preview and a leave-one-out screen of interchain restraints, clearly labelled as approximate and not structure calculations. |
| 🔗 | **HANA integration.** The **Analyze Structure & Restraints** button in HANA checks PyMOL and the Python packages, installs missing packages automatically, and opens HANA-RA on the current job. |
| ▶️ | **Standalone mode.** It also runs without HANA, on any folder containing a PDB and `.tbl` files. |

---

<a id="getting-started"></a>

## ⚙️ Getting started

### Prerequisites

| Requirement | Needed? | Notes |
|---|---|---|
| **Python 3.9 or later** | Required | Declared in [`requirements.txt`](requirements.txt). The application has been tested with Python 3.14. |
| **PySide6 ≥ 6.5**, **numpy ≥ 1.22**, **scipy ≥ 1.8** | Required | Listed in [`requirements.txt`](requirements.txt), the only list of HANA-RA's packages. |
| **PyMOL** (desktop program, version 2.0 or later) | Required for the 3D view | Not a pip package here; see [PyMOL](#pymol) below. Everything except the 3D view works without it. |
| **HANA** | Optional | Needed only to launch HANA-RA from HANA's button, and to produce new structures from the restraints you export. |
| **Xplor-NIH** | Not used by HANA-RA | HANA uses Xplor-NIH (or OpenMM) to calculate structures. HANA-RA only reads their results. |

**Operating systems.** HANA-RA has been developed and tested on **macOS**.
HANA itself runs on macOS and Linux, including NMRBox, and HANA-RA's code includes
Linux and Windows PyMOL locations, but neither platform has been tested yet.

### Installation

<details open>
<summary><b>From HANA (recommended): nothing to install by hand</b></summary>

<br>

Press **Analyze Structure & Restraints** in HANA. Before opening the analyzer,
HANA:

1. **Checks for a usable PyMOL.** If none is found, a dialog explains why and
   links to the [official PyMOL website](https://www.pymol.org/).
2. **Checks the packages.** It compares the packages in `requirements.txt`, at
   the right *versions*, in the Python that will run HANA-RA.
3. **Installs only what is missing or too old,** with a progress dialog.
   Packages go into the Python named by `HANA_STUDIO_PYTHON`, if you set it.
   Otherwise they go into HANA's own environment `~/.hana/studio-venv`, which
   is created when needed. The Python running HANA is never changed.
4. **Opens HANA-RA** on the current job folder.

When everything is already installed, nothing is installed or downloaded. If
installation fails, for example with no internet connection, a dialog offers
**Retry Installation** and **View Details**. Each attempt is logged under
`~/.hana/logs/`.

</details>

<details>
<summary><b>Manual installation (standalone use)</b></summary>

<br>

**macOS / Linux**

```bash
git clone https://github.com/pokynmr/HANA.git
cd HANA
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install -r HANA_Restraint_Studio/requirements.txt
python3 HANA_Restraint_Studio/main.py
```

**Windows** (not yet tested)

```powershell
git clone https://github.com/pokynmr/HANA.git
cd HANA
py -m venv .venv
.venv\Scripts\activate
python -m pip install -r HANA_Restraint_Studio\requirements.txt
python HANA_Restraint_Studio\main.py
```

**As an installed package.** Installing HANA from the repository root with
the `studio` extra also installs HANA-RA and its packages, and adds a
`hana-restraint-studio` command:

```bash
python3 -m pip install ".[studio]"
hana-restraint-studio --version
```

</details>

### PyMOL

HANA-RA uses [PyMOL](https://www.pymol.org/) for all molecular graphics. It
drives the **PyMOL desktop program** in its own, synchronised window.

**PyMOL is never installed through pip.** Install it from the
[official PyMOL website](https://www.pymol.org/), or use a PyMOL you already
have. HANA-RA searches for PyMOL in this order:

| Order | Where |
|---|---|
| 1 | `HANA_PYMOL`, an environment variable naming the PyMOL program, an `.app` bundle or an install folder |
| 2 | A PyMOL chosen earlier with **Browse for PyMOL…** in HANA's PyMOL dialog |
| 3 | `pymol` on your `PATH` |
| 4 | `PyMOL.app` in `/Applications` or `~/Applications`, or anywhere Spotlight finds it |
| 5 | Standard Windows and Linux install folders, including NMRBox's `/usr/software` |
| 6 | HANA's own `~/.hana/pymol-venv`, created by HANA's **PyMOL** button |
| 7 | conda environments (`~/miniforge3`, `~/anaconda3`, …) |
| 8 | POKY's bundled PyMOL |

To use a specific PyMOL:

```bash
export HANA_PYMOL=/Applications/PyMOL.app      # or the path to the pymol program
```

<details>
<summary><b>Check that HANA-RA can use your PyMOL</b></summary>

<br>

From the repository root, run the same check HANA's button runs. It starts
PyMOL briefly with no window, and reports PyMOL's version and Python:

```bash
python3 -c "import sys; sys.path.insert(0, 'HANA_Restraint_Studio/startup'); \
import pymol_detector as p; r = p.detect(); print(r['status'], r['where'], r['version'])"
```

`ok /Applications/PyMOL.app 3.1.6.1` means it is usable. Any other status is
one of `not_installed`, `not_located`, `incompatible` (Python 2, or no
graphical interface) or `launch_failed`. Run `print(p.report_lines(r))` for
every location checked.

</details>

---

<a id="usage"></a>

## 🔬 Usage

### A. Launching from HANA

1. Open HANA and set **Job Folder** to a job that has results. The button is
   enabled once the first cycle has finished.
2. Click **Analyze Structure & Restraints**, next to *Results* and *PyMOL*.
3. HANA checks PyMOL and the Python packages (see [Installation](#installation)).
4. HANA-RA opens on the job folder. It loads
   `HANA_Best_Results/HANA_Final_Model.pdb` and selects the restraint tables,
   then PyMOL opens with the structure.

HANA-RA runs as a separate program. Closing it never closes HANA or stops a
running calculation, and you can reopen it at any time.

### B. Standalone operation

```bash
python3 HANA_Restraint_Studio/main.py                       # then: Select HANA Directory…
python3 HANA_Restraint_Studio/main.py --dir ~/HANA/2GJH     # open a job folder directly
python3 -m HANA_Restraint_Studio --dir ~/HANA/2GJH          # same, as a module (from the repository root)
```

| Option | Effect |
|---|---|
| `--dir DIR` | A HANA job folder, its `HANA_Best_Results`, or any folder with a PDB and `.tbl` files |
| `--no-pymol` | Do not open PyMOL automatically; use **Open PyMOL** later |
| `--version` | Print the version |

Started on its own, HANA-RA runs the same `requirements.txt` check. If
anything is missing, it lists exactly what and prints the command to install it.

**Choosing the structure.** If `HANA_Final_Model.pdb` exists, it is loaded,
because HANA designates it as the final model. Otherwise you choose from the
candidates in HANA's order of preference: ranked models, then the ensemble,
the production cycle and input files. Energies are never used to choose.
**Other PDB…** loads any other file.

### C. File formats

| Format | Direction | Purpose |
|---|---|---|
| `.pdb` | Input | The calculated structure. A multi-model file is analysed on its **first model**. Coordinates are only read, never written. |
| `.tbl` (distance) | Input / output | Xplor-NIH distance restraints: NOE, interface, hydrogen bond, Cα. These are evaluated and can be edited. |
| `.tbl` (other) | Input | Dihedral, RDC, PCS and J-coupling tables are detected and listed, but **not** evaluated. |
| `restraint_modifications_<time>.json` | Output | Full record of an export: every change with its history, the settings used, and statistics before and after. |
| `restraint_modifications_<time>.csv` | Output | The same changes, one row per restraint. |
| `.pdb` (preview) | Output (PyMOL) | The approximate rigid-body preview, labelled `REMARK 250 … NOT AN XPLOR-NIH / HANA CALCULATED STRUCTURE`. |

### D. Example restraint

An illustrative Xplor-NIH distance restraint, not taken from a HANA calculation:

```text
assign (segid A and resid 15 and name HN)
       (segid B and resid 42 and name HA)
       3.0 0.5 0.5
```

The three numbers are *d*, *d*⁻ and *d*⁺. The restraint asks that the proton
HN of residue 15 in chain A and HA of residue 42 in chain B lie
**2.5–3.5 Å** apart:

- lower bound: *d* − *d*⁻ = 2.5 Å
- upper bound: *d* + *d*⁺ = 3.5 Å

It joins the two chains, so HANA-RA lists it as **interchain**.

HANA's own NOE tables usually carry **no segid**, for example
`assign ( resid 2 and name HA* ) ( resid 2 and name HB2* ) 2.70 0.90 0.00`.
HANA applies each such restraint to *each* chain, and HANA-RA evaluates it the
same way. See [Scientific considerations](#scientific-considerations).

### E. Examining and editing restraints

| To… | Do this |
|---|---|
| **View restraints** | The **Restraint Editor** table lists every record of the loaded tables, with ID, source file, both atoms, target, bounds, measured distance, violation, status, chains and notes. Search, filter by file or status, or tick **Interfacial only** / **Modified only**. |
| **Show one in PyMOL** | Select a row. PyMOL draws it in **yellow**, highlights its residues and atoms, and labels the measured distance, the allowed interval and the status. **Selected Restraint** shows the full Xplor-NIH text and per-chain distances. |
| **Find violations** | **View Violations** sorts violated restraints, largest first. A restraint is *violated* when its violation exceeds the threshold: 0.5 Å by default, as in HANA's final report, and adjustable. |
| **Change distances** | **Edit**, or double-click a row. Changing *d*, *d*⁻, *d*⁺ replaces only those numbers, so every `or` alternative is kept as written. |
| **Change atoms** | **Edit** → fields for a simple restraint, or the **Xplor-NIH text** tab for any restraint. The text is parsed and validated before it is accepted. |
| **Add** | **Add**. You choose which table the new restraint belongs to; categories are never merged without your choice. |
| **Disable / restore** | **Remove / Disable** and **Restore**. Disabled restraints stay in the table, shown in grey. |
| **Undo** | **Undo** / **Redo** (⌘Z / ⇧⌘Z), or **Reset All**. |

**PyMOL colours.** Display options: *all compatible*, *interfacial only*,
*violated only*, *selected only* or *hidden*. Each colour is capped at a
configurable number of lines (250 by default), most violated first.

| Colour | Meaning |
|---|---|
| 🟩 green | satisfied |
| 🟥 red | violated |
| ⬜ grey | disabled |
| 🟨 yellow | selected |
| 🟦 cyan | newly added |

**Analysis settings,** in the Analysis panel:

- violation threshold
- how segid-less restraints are applied
- how mismatched atom names are resolved (for example Xplor `HB1`/`HB2`
  against IUPAC `HB2`/`HB3`); every restraint resolved this way is flagged
- r⁻⁶ *sum* or *center* averaging
- **Chain Mapping…** for restraints whose segids differ from the PDB chain IDs

### F. Exporting results

**Export Modified Restraints…** first shows a **validation report**:

- malformed text and invalid numbers, which block the export
- atoms missing from the structure
- negative lower bounds
- restraints on the same atoms whose intervals don't overlap
- duplicates of existing restraints
- the number of disabled restraints

Then it writes one file per modified source table:

```text
Original: noe.tbl
Modified: noe_modified.tbl        (next exports: noe_modified_v2.tbl, noe_modified_v3.tbl, …)
```

- **Location.** Files go to `<job>/Restraint_Studio_Exports/` by default, not
  `HANA_Best_Results`, which HANA rebuilds on every run. Loaded source tables
  are never overwritten.
- **Unchanged records** are copied byte for byte, so valid Xplor-NIH syntax and
  ambiguous assignments are preserved.
- **Edited records** are written in place, optionally preceded by the original
  as a `!HRS-WAS` comment.
- **Disabled records** become `!HRS-DISABLED` comment lines, inactive for
  Xplor-NIH and for HANA's own table readers, or are omitted if you choose.
  Re-opened in HANA-RA, they appear as disabled again.
- **Self-check.** Each exported file is parsed again after writing to confirm
  which restraints are active.
- **Record of changes.** A JSON + CSV record of the changes can be written
  alongside.

> **Editing restraints never moves atoms.** HANA-RA re-evaluates restraints on
> the structure you loaded. New coordinates come only from a new HANA
> calculation with the exported tables.

**Using an exported table in HANA**, either way:

- **New job folder.** Tick **Also prepare a new HANA job folder** in the export
  dialog. This copies the job's `Initial_Files` to `<job>_restraints_v<n>/`,
  with the exported table in place as `noe.tbl`, and leaves the original job
  untouched. Point HANA's Job Folder at it and press **Run HANA**.
- **Manual import.** In HANA, use **Import Files Manually → NOE Restraints →
  Choose**. HANA keeps the table it replaces as `noe.tbl.orig`.

HANA regenerates its interface tables (`all_alt_*.tbl`) on every run and has no
input for them, so an edited interface table cannot be fed back directly. The
export dialog says so.

---

## Example workflow

```text
 📂 Load HANA results  →  🧬 Visualize homodimer  →  📏 Examine restraints  →  ⚠️ Identify violations
                                                                                        │
 🔁 Recalculate with HANA  ←  💾 Export updated .tbl  ←  ✏️ Modify restraints  ←────────┘
```

| Step | In HANA-RA |
|---|---|
| **1. Load** | Click **Analyze Structure & Restraints** in HANA for job `~/HANA/2GJH`. HANA-RA loads `HANA_Best_Results/HANA_Final_Model.pdb` with `HANA_Best_Results/Initial_Files/noe.tbl` and the production cycle's interface table. |
| **2. Visualize** | PyMOL shows the dimer, chain A in pastel blue and chain B in coral, with the interface restraints drawn. |
| **3. Examine** | Tick **Interfacial only**. The Analysis panel shows active, satisfied and violated counts and how many interface residues the restraints cover. |
| **4. Identify** | **View Violations**. Select the worst one: PyMOL highlights its atoms and labels, for example, `… 7.20 A [1.80-6.00] VIOLATED by 1.20 A`. |
| **5. Modify** | Decide from your data: edit its bounds, disable it, or add a restraint you trust. The table, statistics and PyMOL lines update immediately. |
| **6. Export** | **Export Modified Restraints…** → `noe_modified.tbl`, plus the JSON/CSV record of what changed. |
| **7. Recalculate** | Run HANA again with the new table, using the prepared job folder or Import Files Manually. Then compare the new structure in HANA-RA. |

---

## Repository structure

HANA-RA is the `HANA_Restraint_Studio/` folder of the HANA repository:

```text
HANA/                                   the HANA repository
├── HANA_GUI/                           HANA's main window ("Analyze Structure & Restraints" lives here)
└── HANA_Restraint_Studio/              HANA-RA
    ├── main.py                         entry point (standalone and from HANA); __main__.py for python -m
    ├── requirements.txt                the only list of HANA-RA's Python packages
    ├── core/                           scientific core, no GUI code
    │   ├── restraint_parser.py         Xplor-NIH .tbl files → records, losslessly
    │   ├── xplor_selection.py          atom-selection language, wildcards, naming aliases
    │   ├── structure_loader.py         PDB reading (coordinates are never written back)
    │   ├── file_detector.py            HANA folder layout, content-based table classification
    │   ├── restraint_model.py          restraints, edits, undo/redo, history
    │   ├── restraint_analysis.py       distances, violations, statistics
    │   ├── sensitivity_analysis.py     rigid-body preview, leave-one-out screen (approximate)
    │   ├── restraint_exporter.py       validation, export, change record, new job folder
    │   └── session.py                  ties the above together
    ├── gui/                            PySide6 window, restraint table, dialogs, theme
    ├── visualization/
    │   ├── pymol_controller.py         starts and drives PyMOL
    │   └── pymol_server.py             runs inside PyMOL; token-protected local link
    ├── startup/                        checks before launch (standard library only)
    │   ├── dependency_checker.py       requirements.txt versions in the target Python
    │   ├── dependency_installer.py     pip install -r, progress, logs, failure causes
    │   └── pymol_detector.py           finds and test-starts a usable PyMOL
    ├── integration/hana_launcher.py    what HANA's button calls
    ├── examples/synthetic_demo/        a small synthetic structure and table (not real data)
    └── tests/                          unit, GUI, live-PyMOL and HANA-integration tests
```

<details>
<summary><b>Running the tests</b></summary>

<br>

```bash
cd HANA_Restraint_Studio/tests
python3 -m unittest test_restraint_parser test_file_detector test_analysis test_restraint_exporter test_startup
python3 -m unittest test_gui test_startup_gui test_hana_integration   # need PySide6; run offscreen
python3 -m unittest test_pymol_live                                   # needs PyMOL; skipped without it
```

The tests build a **synthetic** HANA job folder (`tests/fixtures.py`). It uses
HANA's real folder layout and table formats and the example `noe.tbl` from
`HANA_GUI/example`. The dimer geometry is real but not experimental. No test
installs packages or opens a PyMOL window.

</details>

---

## Scientific considerations

<details open>
<summary><b>How restraints are evaluated</b></summary>

<br>

- **Bounds:** `assign sel1 sel2 d d⁻ d⁺` admits `[d − d⁻, d + d⁺]`, the lower
  bound floored at 0.
- **Violation:** `max(0, lower − r, r − upper)`, in Å.
- **Multi-atom selections and ambiguous `or` assignments** use Xplor-NIH's
  default *sum* averaging, r_eff = (Σ r⁻⁶)^(−1/6) over every atom pair of
  every alternative. No single pair is singled out: PyMOL draws the largest
  contributor only as a visual aid.
- **Selections HANA-RA cannot evaluate** (`around`, `byres`, `attribute`, …)
  are labelled *unsupported for geometric analysis* and exported unchanged.

</details>

**Violated does not mean wrong.** A violation means the calculated structure
does not satisfy the restraint's limits, under its atom selections and
ambiguity. The cause may be the restraint: a misassignment, or a peak given to
the wrong chain. It may equally be the calculation, other conflicting
restraints, atom-naming conventions, or real conformational averaging. Use
violations to direct attention to a restraint, not as a verdict on it.

**Homodimer interfaces.** Because both chains are identical, a NOE can arise
from either chain or across the interface, so the assignment is often
ambiguous. HANA-RA reports each restraint as **interchain**, **intrachain** or
**intra/inter ambiguous**, from the alternatives it contains. Its default
reading of segid-less tables (one copy per chain) mirrors HANA's. Many
homodimers are close to C₂-symmetric, but HANA-RA does not assume symmetry:
each copy is measured on its own chain, and the worst is reported.

**Restraint editing is not structure recalculation.** Changing a restraint
updates its evaluation and its PyMOL line, never the coordinates. The
**rigid-body preview** and the **leave-one-out screen** are approximate
geometric estimates:

- Only chain B is rotated and translated, both monomers stay rigid, and there
  is no force field.
- The preview appears in PyMOL as a separate object,
  `PREVIEW_rigid_body_APPROX`.
- A large pose change shows that the placement *depends* on a restraint. It is
  not evidence that the restraint is right or wrong.

Physically meaningful new structures require another HANA calculation
(Xplor-NIH or OpenMM).

---

## Troubleshooting

<details>
<summary><b>PyMOL not detected</b></summary>

<br>

HANA's dialog names the case:

- **Not installed:** install PyMOL from the [PyMOL website](https://www.pymol.org/).
- **Not located:** there are signs of PyMOL, such as a `HANA_PYMOL` value or
  an old chosen path, but no program HANA can start. Use **Browse for
  PyMOL…**, choosing `PyMOL.app` on macOS, `PyMOL.exe` or `PyMOLWin.exe` on
  Windows, or the `pymol` program on Linux.
- **Incompatible:** a Python 2 PyMOL, or a `pymol` Python package without a
  graphical interface. Install a current PyMOL desktop program.
- **Failed to start:** open PyMOL on its own to see its error; reinstalling
  usually fixes it.

After fixing it, press **Check Again**. Standalone, set `HANA_PYMOL` (see
[PyMOL](#pymol)), or work without the 3D view (`--no-pymol`).

</details>

<details>
<summary><b>Missing Python packages or installation failed</b></summary>

<br>

- **From HANA:** press **View Details** in the failure dialog for pip's
  output. The full log is in `~/.hana/logs/`. The usual causes are no
  internet connection, a full disk, or an externally managed (system) Python
  named in `HANA_STUDIO_PYTHON`. Fix the cause and press **Retry
  Installation**.
- **Standalone:** HANA-RA prints what is missing. Install it with
  `python3 -m pip install -r HANA_Restraint_Studio/requirements.txt`.
- **HANA-RA's own messages** after launch go to `~/.hana/restraint_studio.log`.

</details>

<details>
<summary><b>Restraint file problems</b></summary>

<br>

- **"Unparsed" records:** text HANA-RA could not read, such as unbalanced
  parentheses or missing numbers. It is kept verbatim, listed with the line
  number, and exported unchanged.
- **"Unresolved" restraints:** a selection matches no atom. Check the
  *Notes* column. Common causes are a structure without hydrogens (proton NOEs
  need a protonated model), atom-naming conventions (see the *Name mismatch*
  setting), or segids that differ from the PDB chain IDs (**Chain
  Mapping…**).
- **Wrong table type:** correct it in the **Type** column of *Restraint
  Files*. Hydrogen-bond tables cannot always be told apart from other
  distance tables by syntax alone.

</details>

<details>
<summary><b>No structure found, or the button is greyed out</b></summary>

<br>

- **The HANA button is disabled** until the job has results (after the first
  cycle), and while a check or installation is running.
- **No structure is found** when the folder has no PDB file. Choose the job
  folder itself or its `HANA_Best_Results`, or pick a file with
  **Other PDB…**.
- **A one-chain structure** loads, but interchain analysis and the rigid-body
  preview need a dimer.

</details>

---

## Contributing

Bug reports and suggestions are welcome through the
[HANA issue tracker](https://github.com/pokynmr/HANA/issues), or by email to the
[POKY user group](https://sites.google.com/view/pokynmr/user-group). Please
include `~/.hana/restraint_studio.log` and, for installation problems, the log
from `~/.hana/logs/`. Code contributions should keep `core/` free of GUI code
and come with tests in `tests/`.

## License

HANA-RA is part of HANA and is distributed under the repository's
[MIT License](../LICENSE).

## Acknowledgments

- **[HANA](../README.md)**, the homodimer structure determination pipeline
  HANA-RA serves, and **[POKY](https://poky.clas.ucdenver.edu)**, whose
  PONDEROSA outputs HANA builds on.
- **[PyMOL](https://www.pymol.org/)** for molecular visualization.
- **[Xplor-NIH](https://nmr.cit.nih.gov/xplor-nih/)**, whose restraint format
  and conventions HANA-RA follows.
- **[Qt for Python (PySide6)](https://doc.qt.io/qtforpython-6/)**,
  **[NumPy](https://numpy.org)** and **[SciPy](https://scipy.org)**.

Citation information for HANA and HANA-RA has not been published in this
repository yet. Until it is, please cite HANA as directed by its authors.
