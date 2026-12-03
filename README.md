<div align="center">

<img src="assets/hana_logo.png" alt="HANA logo" width="110">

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

HANA-RA is **one application with two ways in**. HANA's
**Analyze Structure & Restraints** button opens it on the current job. It also
runs **on its own**, without HANA's window, on any HANA results folder. Both use
the same code. It lives in the `HANA_RA/` folder of the
[HANA repository](https://github.com/pokynmr/HANA). Older parts of the code and
some dialogs still call it **Restraint Studio**.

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
| ▶️ | **Standalone mode.** It runs without HANA's window, on any folder containing a PDB and `.tbl` files. It is started with `main.py` or a launch script, checks and installs its own packages first, and checks PyMOL with the same dialog. |

---

<a id="getting-started"></a>

## ⚙️ Getting started

### Prerequisites

| Requirement | Needed? | Notes |
|---|---|---|
| **Python 3.9 or later** | Required | Declared in [`requirements.txt`](requirements.txt). The full application has been tested with Python 3.14; the non-GUI tests also pass on Python 3.9. |
| **PySide6 ≥ 6.5**, **numpy ≥ 1.22**, **scipy ≥ 1.8** | Required | Listed in [`requirements.txt`](requirements.txt), the only list of HANA-RA's packages. |
| **PyMOL** (desktop program, version 2.0 or later) | Required for the 3D view | Not a pip package here; see [PyMOL](#pymol) below. Everything except the 3D view works without it. |
| **HANA** | Optional | Needed only to launch HANA-RA from HANA's button, and to produce new structures from the restraints you export. |
| **Xplor-NIH** | Not used by HANA-RA | HANA uses Xplor-NIH (or OpenMM) to calculate structures. HANA-RA only reads their results. |

**Operating systems.** HANA-RA is written for **Windows 10/11, macOS and
Linux**, and what has been checked so far is uneven:

| OS | Status |
|---|---|
| macOS | Developed and tested here: both launch modes, the launch scripts, PyMOL.app, and all tests |
| Linux | Expected to work, including NMRBox, where HANA itself runs. Not yet run on Linux; the GitHub Actions workflow covers it once it runs |
| Windows 10/11 | Platform-specific code is in place (`.bat` launcher, `Scripts\python.exe` venvs, Windows PyMOL locations, no console windows for helper processes). **Not yet run on Windows.** HANA's own structure calculation needs Linux, macOS or WSL |

The workflow `.github/workflows/hana-ra.yml` runs the non-GUI tests on all
three systems (Python 3.9 and 3.12), and the GUI tests offscreen on Ubuntu.

### Installation

<details open>
<summary><b>From HANA: nothing to install by hand</b></summary>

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

<details open>
<summary><b>Standalone: get the code, then start a launcher</b></summary>

<br>

```bash
git clone https://github.com/pokynmr/HANA.git
cd HANA
```

Then start HANA-RA with one of these:

| System | Start HANA-RA with |
|---|---|
| macOS | double-click `HANA_RA/HANA-RA.command` in Finder, or run `HANA_RA/launch_hana_ra.sh` |
| Linux | `HANA_RA/launch_hana_ra.sh` |
| Windows | double-click `HANA_RA\launch_hana_ra.bat`, or run it in a terminal |
| Any | `python3 HANA_RA/main.py` (`python HANA_RA\main.py` on Windows) |

**The first start installs what is missing.** `main.py` checks
`requirements.txt` with the standard library only, before anything needs
PySide6, and reports progress in the terminal:

- **Packages already present:** it starts at once.
- **An activated venv or conda environment:** the missing packages are
  installed into it.
- **A system or global Python:** that Python is not changed. HANA-RA uses, or
  creates, `~/.hana/studio-venv`, the same environment HANA's button uses,
  installs there, and restarts itself with it.
- **An unsafe environment** (externally managed, read-only, no pip, or Python
  older than 3.9): it explains why and prints the manual commands instead.

Set `HRS_NO_INSTALL=1` to only report what is missing.

**The launch scripts choose the Python** in this order: `HANA_RA_PYTHON`,
`HANA_STUDIO_PYTHON`, the activated venv, the activated conda environment, then
`python3` (Windows: the `py` launcher, then `python`). After the first start,
the messages and any errors stay in the terminal window.

</details>

<details>
<summary><b>Installing the packages yourself</b></summary>

<br>

**macOS / Linux**

```bash
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install -r HANA_RA/requirements.txt
python3 HANA_RA/main.py
```

**Windows** (PowerShell)

```powershell
py -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -r HANA_RA\requirements.txt
python HANA_RA\main.py
```

**As an installed package.** Installing HANA from the repository root with the
`studio` extra installs HANA-RA and its packages, and adds a `hana-ra` command.
The older name `hana-restraint-studio` still works.

```bash
python3 -m pip install ".[studio]"
hana-ra --version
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
| 2 | A PyMOL chosen earlier with **Browse for PyMOL…** in the PyMOL dialog (HANA's or HANA-RA's; both remember it in `~/.hana/gui_settings.json`) |
| 3 | `pymol` on your `PATH` |
| 4 | `PyMOL.app` in `/Applications` or `~/Applications`, or anywhere Spotlight finds it |
| 5 | Standard Windows and Linux install folders, including NMRBox's `/usr/software` |
| 6 | HANA's own `~/.hana/pymol-venv`, created by HANA's **PyMOL** button |
| 7 | conda environments (`~/miniforge3`, `~/anaconda3`, …) |
| 8 | POKY's bundled PyMOL |

To use a specific PyMOL:

```bash
export HANA_PYMOL=/Applications/PyMOL.app      # macOS/Linux: the app, or the pymol program
```
```powershell
$env:HANA_PYMOL = "C:\Program Files\PyMOL\PyMOLWin.exe"   # Windows (PowerShell)
```

In both modes PyMOL is checked before it is used. If no usable PyMOL is found,
the themed **PyMOL Installation Required** dialog explains why. It offers
**Download PyMOL** ([pymol.org](https://www.pymol.org/)), **Browse for
PyMOL…**, **Check Again** and **Cancel**. After **Cancel**, HANA-RA keeps
working without the 3D view; **Reconnect PyMOL** checks again later.

<details>
<summary><b>Check that HANA-RA can use your PyMOL</b></summary>

<br>

From the repository root, run the same check HANA's button runs. It starts
PyMOL briefly with no window, and reports PyMOL's version and Python:

```bash
python3 -c "import sys; sys.path.insert(0, 'HANA_RA/startup'); \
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

### A. Launching from HANA (integrated mode)

1. Open HANA and set **Job Folder** to a job that has results. The button is
   enabled once the first cycle has finished.
2. Click **Analyze Structure & Restraints**, next to *Results* and *PyMOL*.
3. HANA checks PyMOL and the Python packages (see [Installation](#installation)).
4. HANA-RA opens on that job. HANA passes it:
   - the job folder (`--dir`)
   - the final model `HANA_Best_Results/HANA_Final_Model.pdb`, when it exists
     (`--structure`)
   - the PyMOL it has just checked, so PyMOL is not searched for a second time

   HANA-RA then detects and selects the restraint tables itself, and PyMOL
   opens with the structure.

HANA-RA runs as a separate program in its own process, so it never shares
HANA's window or event loop. Closing it never closes HANA or stops a running
calculation. While HANA is preparing it, the button is disabled, so it is not
started twice; once it is open, you can reopen it at any time.

### B. Standalone mode

Start it with a launch script or `main.py` (see [Installation](#installation)).
HANA's window is never opened or imported.

```bash
python3 HANA_RA/main.py                       # then: Browse… for a HANA directory
python3 HANA_RA/main.py --dir ~/HANA/2GJH     # open a job folder directly
python3 -m HANA_RA --dir ~/HANA/2GJH          # same, as a module (from the repository root)
HANA_RA/launch_hana_ra.sh --dir ~/HANA/2GJH   # launch scripts take the same options
```

1. **Browse…** (next to *Directory*) opens your system's folder chooser. You can pick
   a HANA job folder, its `HANA_Best_Results`, or any folder with a PDB and
   `.tbl` files. Paths with spaces and non-ASCII characters are fine.
2. HANA-RA scans the folder (without changing anything in it), lists the
   structures and the restraint tables with their detected types, and loads
   the final model with the tables ticked in *Directory & restraint files*.
3. Open *Directory & restraint files* (folded once a job is loaded), tick other
   tables and press **Load Selected Files**, or pick another model
   in *Structure* (**Other PDB…** for any file).

| Option | Effect |
|---|---|
| `--dir DIR` | A HANA job folder, its `HANA_Best_Results`, or any folder with a PDB and `.tbl` files |
| `--structure PDB` | The model to analyse, instead of the one detected |
| `--tables TBL [TBL …]` | The restraint tables to load, instead of the detected selection |
| `--no-pymol` | Do not open PyMOL automatically; use **Open PyMOL** later |
| `--version` | Print the version (needs no packages) |

**Choosing the structure.** If `HANA_Final_Model.pdb` exists, it is loaded,
because HANA designates it as the final model. Otherwise you choose from the
candidates in HANA's order of preference: ranked models, then the ensemble,
the production cycle and input files. Energies are never used to choose.
**Default tables:** the NOE table and the production cycle's interface table.
A folder without either starts with its other distance tables.

### The window

The window opens at about 1100 × 750, or smaller when the screen has less
room. It can be resized down to roughly 640 × 400, and every panel stays
reachable through scrolling and the tabs.

| Area | What is there |
|---|---|
| **Header** | Directory (**Browse…**, **Scan**) and the structure being analysed (**Other PDB…**). |
| *Directory & restraint files* | Collapsible. The model's full path and the detected tables, with their type and origin; tick tables and **Load Selected Files**. It folds itself once a job is loaded, and its title then summarises what is loaded. |
| **Structure Overview** tab | The loaded structure (chains, residues, hydrogens, tables) and the PyMOL controls (**Open**, **Refresh**, **Reset View**, which lines to draw), beside the message log. |
| **Restraint Explorer** tab | The restraint table with search and filters, the *Selected Restraint* details panel, and **Add**, **Edit**, **Disable**, **Restore**, **Undo**, **Redo**, **Reset All**. |
| **Interface Analysis** tab | Statistics, **View Violations**, **Interfacial Only**, the rigid-body preview and the before/after comparison. Collapsible *Analysis settings* and *Sensitivity analysis (approximate)*. |
| **Export & Results** tab | Every restraint you changed, **Export Modified Restraints…**, and the folder, format and last export. |
| **Footer** | Always visible: the restraint and change counts, **Refresh PyMOL** and **Export Modified Restraints…**. |

Panel dividers can be dragged. The divider positions, the last tab, the
table's columns and the window size are remembered in
`~/.hana/hana_ra_layout.ini`; delete that file to return to the defaults.
Switching tabs never reloads anything, and the selected restraint and your
edits are the same on every tab.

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
| **View restraints** | The **Restraint Explorer** tab lists every record of the loaded tables. It shows ID, residues/atoms, target, measured distance, violation and status by default. Right-click the header to show the source file, separate chain/residue/atom columns, bounds, chains and notes. Search, filter by file or status, or tick **Interfacial only** / **Modified only**. |
| **Show one in PyMOL** | Select a row. PyMOL draws it in **yellow**, highlights its residues and atoms, and labels the measured distance, the allowed interval and the status. The **Selected Restraint** panel beside the table shows the full Xplor-NIH text and per-chain distances. |
| **Find violations** | **View Violations** (Interface Analysis tab) opens the Restraint Explorer and sorts violated restraints, largest first. A restraint is *violated* when its violation exceeds the threshold: 0.5 Å by default, as in HANA's final report, and adjustable. |
| **Change distances** | **Edit**, or double-click a row. Changing *d*, *d*⁻, *d*⁺ replaces only those numbers, so every `or` alternative is kept as written. |
| **Change atoms** | **Edit** → fields for a simple restraint, or the **Xplor-NIH text** tab for any restraint. The text is parsed and validated before it is accepted. |
| **Add** | **Add**. You choose which table the new restraint belongs to; categories are never merged without your choice. |
| **Disable / restore** | **Disable** and **Restore**. Disabled restraints stay in the table, shown in grey. |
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

**Analysis settings,** under *Analysis settings* on the Interface Analysis tab:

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
| **3. Examine** | Open **Interface Analysis** and press **Interfacial Only**. The tab shows active, satisfied and violated counts and how many interface residues the restraints cover. |
| **4. Identify** | **View Violations**. Select the worst one: PyMOL highlights its atoms and labels, for example, `… 7.20 A [1.80-6.00] VIOLATED by 1.20 A`. |
| **5. Modify** | Decide from your data: edit its bounds, disable it, or add a restraint you trust. The table, statistics and PyMOL lines update immediately. |
| **6. Export** | **Export Modified Restraints…** → `noe_modified.tbl`, plus the JSON/CSV record of what changed. |
| **7. Recalculate** | Run HANA again with the new table, using the prepared job folder or Import Files Manually. Then compare the new structure in HANA-RA. |

---

## Repository structure

All of HANA-RA is in the `HANA_RA/` folder of the HANA repository. Both launch
modes run the same `main.py`, window and analysis code; there is no second copy.

```text
HANA/                                   the HANA repository
├── HANA_GUI/                           HANA's main window ("Analyze Structure & Restraints")
├── .github/workflows/hana-ra.yml       tests on Windows, macOS and Ubuntu
└── HANA_RA/                            HANA-RA
    ├── main.py                         the entry point for both modes (stdlib until the bootstrap is done)
    ├── __main__.py                     python -m HANA_RA
    ├── launch_hana_ra.sh               launcher, macOS / Linux
    ├── HANA-RA.command                 launcher, macOS Finder double-click
    ├── launch_hana_ra.bat              launcher, Windows
    ├── requirements.txt                the only list of HANA-RA's Python packages
    ├── assets/                         logo and icon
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
    ├── gui/                            PySide6
    │   ├── app.py                      creates the application and window (both modes)
    │   ├── main_window.py              the window; restraint table, editor and export dialogs beside it
    │   ├── layout.py                   collapsible sections, scroll areas, fitting to the screen
    │   ├── pymol_dialog.py             "PyMOL Installation Required" (standalone)
    │   └── theme.py                    HANA's palette, without importing HANA
    ├── visualization/
    │   ├── pymol_controller.py         starts and drives PyMOL
    │   └── pymol_server.py             runs inside PyMOL; token-protected local link
    ├── startup/                        before the GUI (standard library only)
    │   ├── bootstrap.py                standalone: check, install where safe, restart
    │   ├── dependency_checker.py       requirements.txt versions in the target Python
    │   ├── dependency_installer.py     pip install -r, progress, logs, failure causes
    │   ├── pymol_detector.py           finds and test-starts a usable PyMOL (all OSes)
    │   └── platform_support.py         Windows / macOS / Linux differences, shared settings
    ├── integration/hana_launcher.py    what HANA's button calls; also the environment rules
    ├── examples/synthetic_demo/        a small synthetic structure and table (not real data)
    └── tests/                          unit, GUI, launch-mode, live-PyMOL and HANA-integration tests
```

<details>
<summary><b>Running the tests</b></summary>

<br>

```bash
cd HANA_RA/tests
python3 -m unittest test_restraint_parser test_file_detector test_analysis test_restraint_exporter test_startup test_standalone
python3 -m unittest test_gui test_startup_gui test_hana_integration test_layout   # need PySide6; run offscreen
python3 make_screenshots.py /tmp/hana_ra_shots                         # every tab at 1920x1080 ... 1024x768
python3 -m unittest test_pymol_live                                   # needs PyMOL; skipped without it
```

`test_standalone` starts HANA-RA for real in both modes, closes it once the job
is loaded, and checks that standalone mode never imports HANA's window. It also
covers paths with spaces and non-ASCII characters, the bootstrap, the
environment rules and the standalone PyMOL dialog. These launch tests need
PySide6 and skip themselves without it.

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

The dialog (HANA's or HANA-RA's) names the case:

- **Not installed:** install PyMOL from the [PyMOL website](https://www.pymol.org/).
- **Not located:** there are signs of PyMOL, such as a `HANA_PYMOL` value or
  an old chosen path, but no program HANA can start. Use **Browse for
  PyMOL…**, choosing `PyMOL.app` on macOS, `PyMOL.exe` or `PyMOLWin.exe` on
  Windows, or the `pymol` program on Linux.
- **Incompatible:** a Python 2 PyMOL, or a `pymol` Python package without a
  graphical interface. Install a current PyMOL desktop program.
- **Failed to start:** open PyMOL on its own to see its error; reinstalling
  usually fixes it.

After fixing it, press **Check Again**, or set `HANA_PYMOL` (see
[PyMOL](#pymol)). You can also work without the 3D view: press **Cancel**, or
start with `--no-pymol`.

</details>

<details>
<summary><b>Missing Python packages or installation failed</b></summary>

<br>

- **From HANA:** press **View Details** in the failure dialog for pip's
  output. The full log is in `~/.hana/logs/`. The usual causes are no
  internet connection, a full disk, or an externally managed (system) Python
  named in `HANA_STUDIO_PYTHON`. Fix the cause and press **Retry
  Installation**.
- **Standalone:** the terminal shows what is missing, what is being
  installed and where, and why an installation failed. If it explains that
  the environment cannot be changed, use the commands it prints, or activate
  a venv of your own and start again.
- **HANA-RA's own messages:** when opened from HANA they go to
  `~/.hana/restraint_studio.log`; standalone, they appear in the terminal.

</details>

<details>
<summary><b>The wrong Python is used</b></summary>

<br>

- **Choose one explicitly.** Set `HANA_RA_PYTHON` (launch scripts only) or
  `HANA_STUDIO_PYTHON` (launch scripts, HANA's button, and the bootstrap) to
  that interpreter.
- **Use an environment of your own.** Activate your venv or conda environment
  before starting. HANA-RA installs into an activated environment, never into
  a system Python. Its own fallback environment is `~/.hana/studio-venv`; delete
  that folder to have it rebuilt.
- **What HANA's button last used** is recorded in `~/.hana/studio_state.json`.

</details>

<details>
<summary><b>Starting HANA-RA on Windows, macOS or Linux</b></summary>

<br>

- **macOS:** the first time you double-click `HANA-RA.command`, macOS may refuse
  to open it. Use right-click → **Open** once. If it says "permission denied",
  run `chmod +x HANA_RA/HANA-RA.command HANA_RA/launch_hana_ra.sh`.
- **Linux:** if Qt reports *could not load the Qt platform plugin "xcb"*,
  install the system libraries Qt needs. On Debian/Ubuntu:
  `sudo apt install libxcb-cursor0 libxkbcommon-x11-0 libegl1`. On a remote
  machine, use the NMRBox desktop, VNC or `ssh -X`.
- **Windows:** if `python` opens the Microsoft Store, install Python from
  [python.org](https://www.python.org/downloads/) (tick *Add to PATH*). The
  launcher prefers the `py` launcher. PyMOL is usually
  `C:\Program Files\PyMOL\PyMOLWin.exe`; set `HANA_PYMOL` if it is elsewhere.
- **Startup errors** stay visible: the launch scripts keep their window open
  when HANA-RA exits with an error.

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
- **No restraint table is ticked, or the wrong one.** Detection reads file
  contents, not names. If a table is not recognised, set its **Type** in
  *Restraint Files*, tick it and press **Load Selected Files**, or start with
  `--tables`.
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
