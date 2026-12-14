# Changelog

## 1.1.1 – 2026-12-12

**All three tools (`AS4RAW.py`, `AS4RAW_QGIS.py`, `AS4RAW.lsp`)**
- Points without code get `---` in the point list (was `-`) – the empty code of AS4CAD and AS4QGIS, so every program shows the same code and layer name.

**`AS4RAW.lsp` with AS4CAD 1.3.9**
- New output **Reimport**: correct a raw file that was imported before, run AS4RAW with it and choose *Reimport* – everything that file drew is replaced (AS4CAD's `AS4REIMPORT`). Offered only when AS4CAD 1.3.9 or later is loaded.
- *Import* is one UNDO step: a single UNDO removes the imported objects and the layers the import created.

## 1.1.0 – 2026-12-05

**Long ArchSurv IDs**
- Point IDs with a feature number of 4 to 6 digits and a sequence number of 3 to 6 digits are kept as they are, e.g. `10462A02001` (feature 10,462) or `0009E71078453` (find no. 78,453). Before, only 10-character IDs counted as ArchSurv IDs.
- *Restore ArchSurv IDs* fills up only a feature number shorter than 4 digits (`37A03005` → `0037A03005`); longer IDs are never changed.
- *Only ArchSurv IDs* keeps long IDs and leaves out IDs that are too short or too long (`0010A0201`, `1234567A02001`).
- The detection of the Leica code-line position groups points by the digits before the letter, so it works with long feature numbers too.

**AS4CAD**
- With AS4CAD 1.3.8 or later, *Import* records the raw file as `originfile` (before: the temporary point list) and applies a `<name>_void.csv` next to the raw file. Older AS4CAD versions work as before.
- Long IDs need AS4CAD 1.3.8 or later on import; older versions skip them as invalid.

**Fixed**
- `AS4RAW.lsp`: a variable of the GSI reader was not declared local, and one was declared but never used (no visible effect).

**Texts**
- The manual of the desktop program and the help of the QGIS tool explain long IDs.

**Checked with**
- All files in `examples/`: identical output to 1.0.0, and LISP identical to Python.
- A Leica TS06 GSI16 day file (1929 points) extended by 18 measurements with long IDs: LISP identical to Python, with and without *Only ArchSurv IDs*.

## 1.0.0 – 2026-12-02

First release.

**Tools**
- `AS4RAW.py` – desktop program with window (tabs *Convert* and *Manual*) and command line; Python 3 only.
- `AS4RAW_QGIS.py` – QGIS Processing tool in the AS4QGIS group; creates an editable ArchSurv point layer and remembers its settings in the project.
- `AS4RAW.lsp` – CAD command `AS4RAW` for AutoCAD and BricsCAD; imports with AS4IMPORT or saves the CSV wherever you choose.

**Formats**
- Leica GSI8 / GSI16 and IDX, Sokkia SDR33, Nikon RAW V2.00, Carlson RW5, delimited text (CSV, TXT, ASC).
- Points from angles and distances are computed (GSI, SDR33 in gon/mil, Nikon and RW5 in gon or degrees), including traverses and stations without coordinates (local 0/0/0).

**ArchSurv rules**
- Restores 10-character ArchSurv IDs that GSI cut to fewer digits.
- Finds out where Leica code lines belong (before, after, sticky).
- Option *Only ArchSurv IDs*.
- Lists every line it cannot use, with line number, and never stops on it.
- Warns about GSI8 truncation, feet and longitude/latitude.

**Checked with**
- Leica TS06 field data (GSI16 = TS06 ASC = IDX within 1 mm).
- GSI8/GSI16 files of other Leica instruments, an SDR33 file of a Sokkia SET5F, Nikon DTM-330 / NPL-350 / NPL-352 files, a Leica TPS1200 RW5 export and a SurvCE traverse.
- The examples in `examples/`: one excavation day (550 points) as exported by Leica, Sokkia, Nikon, Carlson and Trimble devices, all identical to the expected result.
