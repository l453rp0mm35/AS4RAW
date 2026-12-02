# Changelog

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
