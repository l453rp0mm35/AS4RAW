<img src="docs/images/as4_logo.png" alt="AS4 logo" width="120">

# AS4RAW

**AS4RAW turns the raw files of total stations and GNSS receivers into ArchSurv point lists** – the input of [AS4QGIS](https://github.com/l453rp0mm35/ArchSurv4QGIS) Synthesis and [AS4CAD](https://github.com/l453rp0mm35/ArchSurv4CAD).

Many instruments cannot export a plain `point_ID,x,y,z,code` table: they write Leica GSI, Sokkia SDR, Nikon RAW, Carlson RW5 or their own text layout, drop leading zeros of point IDs, keep codes on separate lines or store angles and distances instead of coordinates. AS4RAW reads these files and writes the one list ArchSurv needs:

```
point_ID,x,y,z,code
0037A03005,-54355.252,363976.921,203.577,VF
```

`x` = east, `y` = north, `z` = height, in the projected system the instrument works in (for example MGI / Austria GK East, EPSG:31256).

> [!IMPORTANT]
> **Leica instruments: always export GSI16, never GSI8.** GSI8 has room for only 8 characters per value, so the 10-character ArchSurv ID `0037A03005` is cut to `37A03005` or `0037A030` – the running number is lost and cannot be recovered. AS4RAW warns about every ID that may have been cut. GSI16 holds 16 characters, enough for every ArchSurv ID including the long ones (up to 15 characters).

**Long IDs (new in 1.1):** AS4RAW keeps ArchSurv IDs with longer feature and sequence numbers as they are – feature 4 to 6 digits, sequence number 3 to 6 digits, e.g. `10462A02001` (feature 10,462) or `0009E71078453` (find no. 78,453). That allows up to 999,999 features and up to 999,999 points, finds or samples per feature and letter. AS4CAD 1.3.8 reads them.

---

## Three tools, one result

| File | Tool | Needs |
|---|---|---|
| [`AS4RAW.py`](AS4RAW.py) | **Desktop program** – window and command line; writes point lists for AS4QGIS and AS4CAD | **[Python 3](https://www.python.org/downloads/)** (3.6 or newer) |
| [`AS4RAW_QGIS.py`](AS4RAW_QGIS.py) | **QGIS tool** – extension of [AS4QGIS](https://github.com/l453rp0mm35/ArchSurv4QGIS): an editable point layer, ready for Synthesis | QGIS (tested with QGIS 4.2) |
| [`AS4RAW.lsp`](AS4RAW.lsp) | **CAD command** – extension of [AS4CAD](https://github.com/l453rp0mm35/ArchSurv4CAD): imports straight into the drawing with AS4IMPORT | AutoCAD (tested with AutoCAD 2027) or BricsCAD |

All three read the same formats and produce identical point lists.

---

## Supported formats

| Format | Files | Instruments and software | Example |
|---|---|---|---|
| Leica GSI16 / GSI8 | `.gsi` | Leica TS02–TS16, FlexLine, TPS400–1200, Builder | [leica_gsi16.gsi](examples/leica_gsi16.gsi) |
| Leica IDX | `.idx` | Leica TS06 and other FlexLine / Builder instruments | – |
| Sokkia SDR33 | `.sdr` | Sokkia CX, iM, FX, SET series (output format SDR33) | [sokkia_sdr33_observations_gon.sdr](examples/sokkia_sdr33_observations_gon.sdr) |
| Nikon RAW V2.00 | `.raw` | Nikon DTM, NPL, Nivo | [nikon_raw_gon.raw](examples/nikon_raw_gon.raw) |
| Carlson RW5 | `.rw5` | Carlson SurvCE / SurvPC, MicroSurvey FieldGenius, Spectra Survey Pro | [carlson_rw5_gon.rw5](examples/carlson_rw5_gon.rw5) |
| Delimited text | `.csv` `.txt` `.asc` | Trimble Access, Topcon MAGNET, Hilti PROFIS Layout, GeoMax, Leica ASCII / TS06 ASC, GNSS receivers | [trimble_NE_no_header.csv](examples/trimble_NE_no_header.csv) |

The format is recognised from the file content. Points stored as angles and distances (GSI, SDR33, Nikon, RW5) are computed from the station. Text files are read with any delimiter (tab `;` `|` `,` blanks), with decimal point or comma, with or without a header row.

---

## Desktop program

> **Requirement: [Python 3](https://www.python.org/downloads/)** (3.6 or newer). On Windows tick *Add Python to PATH* during installation. Linux additionally needs the package `python3-tk`. Nothing else has to be installed.

Double-click `AS4RAW.py` (macOS and Linux: `python3 AS4RAW.py`).

1. **Files…** – one or more files.
2. **Save to** – next to each file or into a folder. Each file becomes `<name>_as4.csv`.
3. **Convert** – the log lists the points written and every line that was left out.

![AS4RAW desktop program](docs/images/desktop.png)

A typical Leica GSI16 file – station lines, code lines (word 41) and measurements with point ID, angles, distance and coordinates:

![Leica GSI16 input file](docs/images/desktop_gsi_input.png)

…becomes this ArchSurv point list – IDs complete, each code with its point, stations as extra rows:

![ArchSurv point list](docs/images/desktop_csv_output.png)

The tab **Manual** describes every option and shows an example of each format.

![Manual tab](docs/images/desktop_manual.png)

Command line:

```
python AS4RAW.py job.gsi                       # job_as4.csv next to job.gsi
python AS4RAW.py *.gsi --outdir lists --as4-only
python AS4RAW.py --help
```

---

## QGIS tool – extension of AS4QGIS

`AS4RAW_QGIS.py` brings AS4RAW into [AS4QGIS](https://github.com/l453rp0mm35/ArchSurv4QGIS): it replaces the manual Delimited Text import before Synthesis.

**Install:** Processing Toolbox → Python icon → **Add Script to Toolbox…** → `AS4RAW_QGIS.py`. The tool appears under **Scripts → AS4QGIS → AS4RAW**.

Choose the survey file and the coordinate reference system of the measurements. The tool remembers its last settings in the QGIS project.

![AS4RAW dialog in QGIS](docs/images/qgis_tool.png)

The result is an editable point layer `point_ID, x, y, z, code`:

![ArchSurv point layer in QGIS](docs/images/qgis_layer.png)

…which goes straight into **AS4QGIS Synthesis**:

![AS4QGIS Synthesis result](docs/images/qgis_synthesis.png)

---

## CAD command – extension of AS4CAD

AS4RAW in CAD brings the raw file straight into the drawing through AS4IMPORT, without a separate conversion step.

**Install:** `APPLOAD` → `AS4RAW.lsp` (together with `AS4CAD.lsp`), then type `AS4RAW`. For long IDs use it with **AS4CAD 1.3.8 or later** – older AS4CAD versions skip them on import.

![Command AS4RAW](docs/images/cad_command.png)

1. Pick the survey file.
2. Leica GSI: where code lines belong (`Detect` finds out). Text without header: column order.
3. Only ArchSurv IDs: `Yes` / `No`.
4. Output: **Import** (straight into the drawing with AS4IMPORT), **Save** (CSV wherever you choose) or **Both**. With AS4CAD 1.3.8 or later, the imported objects name the raw file as their `originfile`, and a `<name>_void.csv` next to the raw file (lines to leave out) is applied. With AS4CAD 1.3.9 or later there is a fourth output, **Reimport**: after correcting a raw file that was imported before, it replaces everything that file drew (AS4CAD's `AS4REIMPORT`); and one UNDO reverts an import.

Without AS4CAD loaded, AS4RAW saves the CSV.

![Drawing after AS4RAW and AS4IMPORT](docs/images/cad_as4import.png)

---

## Output

- One file for both: QGIS reads the header row as field names, AS4IMPORT skips it.
- 3 decimals, `---` for points without code (the empty code of AS4CAD and AS4QGIS).
- Station rows (code `station`) can be switched off.

Lines that cannot be used are listed with their line number and left out – the conversion never stops because of them:

![Log with problem lines](docs/images/output_log.png)

## Options

| Option | What it does |
|---|---|
| Restore ArchSurv IDs | GSI drops leading zeros (`37A03005`); AS4RAW restores the 10-character ID `0037A03005`. Only a feature number shorter than 4 digits is filled up; long IDs stay as they are. |
| Code lines (GSI) | A Leica code line (word 41) can belong to the next measurement, the previous one or all following ones. *auto* tries all three and takes the one that gives the ArchSurv features consistent codes. |
| Only ArchSurv IDs | Keeps stations and ArchSurv IDs – 4–6 digits, a letter, the 2-digit shape type and a 3–6-digit sequence number (`0000A00000` … `000000A00000000`); tie points (`PP33`) and typing errors (`F185A71001`, `0010A0201`) are listed and left out. |
| Station rows | Writes the instrument stations as extra rows. |
| Column order | Text files without header: point–east–north (PENZD) or point–north–east (PNEZD). |

**Local coordinates:** a file without station coordinates is computed from a station at 0/0/0, as the instruments do themselves – the log says so.
**Longitude/latitude:** AS4RAW does not transform. If all coordinates look like degrees, the log warns; export projected coordinates or reproject in QGIS.

---

## Examples

[`examples/`](examples) holds one excavation day (550 points, two stations) as exported by a Leica, Sokkia, Nikon, Carlson and Trimble device. Every file gives the same points as [`expected_as4.csv`](examples/expected_as4.csv). [`leica_gsi_problem_lines.gsi`](examples/leica_gsi_problem_lines.gsi) shows how problem lines are reported.

Text files without header: choose the column order. `trimble_NE_no_header.csv` lists north before east (PNEZD).

## Licence

[MIT](LICENSE)
