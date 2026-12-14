# -*- coding: utf-8 -*-
"""
AS4RAW_QGIS.py - AS4RAW for QGIS, helper tool of AS4QGIS (MIT licence)
https://github.com/l453rp0mm35/AS4RAW

Reads survey data (Leica GSI/IDX, Sokkia SDR33, Nikon RAW, Carlson RW5,
CSV/TXT/ASC) and creates an editable ArchSurv point layer (point_ID, x, y,
z, code) for the AS4QGIS Synthesis models. The last settings are stored in
the QGIS project.

Install once: Processing Toolbox -> Python icon -> "Add Script to
Toolbox..." -> this file. It appears under Scripts -> AS4QGIS.
"""

import html
import os

from qgis.PyQt.QtCore import QByteArray, QCoreApplication
from qgis.PyQt.QtGui import QIcon, QPixmap
from qgis.core import (QgsFeature, QgsFeatureSink, QgsField, QgsFields, QgsGeometry,
                       QgsPoint, QgsProcessing, QgsProcessingAlgorithm,
                       QgsProcessingException, QgsProcessingParameterBoolean,
                       QgsProcessingParameterCrs, QgsProcessingParameterEnum,
                       QgsProcessingParameterFeatureSink, QgsProcessingParameterFile,
                       QgsProject, QgsWkbTypes)

# --- BEGIN CORE --- (identical in AS4RAW.py and AS4RAW_QGIS.py)
import math
import os
import re

AS4RAW_VERSION = "1.1.1"

# GSI unit digit (position 6 of a word) -> divisor for lengths
#   0 = m (last digit 1 mm), 1 = ft (1/1000 ft), 6 = m (1/10 mm),
#   7 = ft (1/10000 ft), 8 = m (1/100 mm)
LENGTH_DIVISOR = {"0": 1000.0, "1": 1000.0, "6": 10000.0, "7": 10000.0, "8": 100000.0}
FEET_UNITS = ("1", "7")

CODE_BLOCK_MODES = ("before", "after", "sticky", "none")

# an ArchSurv ID after the GSI zero padding was stripped:
# up to 6 digits (feature), 1 letter (container/property), 5 to 8 digits
# (2-digit shape type + 3- to 6-digit sequence number)
AS4_STRIPPED = re.compile(r"^(\d{0,6})([A-Za-z])(\d{5,8})$")


class GsiWord(object):
    """One GSI data word, e.g. '81..00+0000000012345678'."""

    __slots__ = ("wi", "info", "sign", "data", "raw")

    def __init__(self, wi, info, sign, data, raw):
        self.wi = wi
        self.info = info
        self.sign = sign
        self.data = data
        self.raw = raw

    @property
    def unit(self):
        return self.info[3] if len(self.info) == 4 else ""

    @property
    def is_gsi8(self):
        return len(self.data) == 8

    def text(self):
        """Alphanumeric value with the GSI zero padding removed."""
        t = self.data.lstrip("0")
        return t

    def length(self):
        """Length/coordinate value in the file's length unit."""
        if not self.data.isdigit():
            raise ValueError("not numeric: %s" % self.raw)
        div = LENGTH_DIVISOR.get(self.unit)
        if div is None:
            raise ValueError("unit '%s' is not a length unit: %s" % (self.unit, self.raw))
        v = int(self.data) / div
        return -v if self.sign == "-" else v

    def angle_rad(self):
        """Angle value in radians."""
        if not self.data.isdigit():
            raise ValueError("not numeric: %s" % self.raw)
        u = self.unit
        d = self.data
        if u == "2":      # 400 gon, 5 decimals
            rad = int(d) / 100000.0 * math.pi / 200.0
        elif u == "3":    # 360 deg decimal, 5 decimals
            rad = math.radians(int(d) / 100000.0)
        elif u == "4":    # 360 deg sexagesimal DDDMMSSs (s = 1/10 second)
            d = d.rjust(8, "0")
            deg = int(d[:-5])
            mins = int(d[-5:-3])
            secs = int(d[-3:]) / 10.0
            rad = math.radians(deg + mins / 60.0 + secs / 3600.0)
        elif u == "5":    # 6400 mil, 4 decimals
            rad = int(d) / 10000.0 * 2.0 * math.pi / 6400.0
        else:
            raise ValueError("unit '%s' is not an angle unit: %s" % (u, self.raw))
        return -rad if self.sign == "-" else rad


def parse_word(token):
    """Parse one whitespace-separated GSI token. Returns GsiWord or None."""
    tok = token.strip()
    if tok.startswith("*"):
        tok = tok[1:]
    if len(tok) < 8:
        return None
    wi, info, sign, data = tok[0:2], tok[2:6], tok[6], tok[7:]
    if not wi.isdigit() or sign not in "+-":
        return None
    return GsiWord(wi, info, sign, data, token)


def parse_line(line):
    """Split a GSI line into a dict {word index: GsiWord} (first one wins)."""
    words = {}
    for tok in line.split():
        w = parse_word(tok)
        if w is not None and w.wi not in words:
            words[w.wi] = w
    return words


def restore_as4_id(pid):
    """'37A03005' -> '0037A03005' if it has the ArchSurv shape, else unchanged.
    Only a feature number shorter than 4 digits is padded; longer IDs
    (feature 4-6 digits, sequence number 3-6 digits) stay as they are."""
    m = AS4_STRIPPED.match(pid)
    if m and len(m.group(1)) < 4:
        return m.group(1).rjust(4, "0") + m.group(2) + m.group(3)
    return pid


class Record(object):
    __slots__ = ("pid", "x", "y", "z", "code", "line_no", "source")

    def __init__(self, pid, x, y, z, code, line_no, source):
        self.pid = pid
        self.x = x
        self.y = y
        self.z = z
        self.code = code
        self.line_no = line_no
        self.source = source   # 'coords' | 'polar' | 'station'


def _f3(v):
    """3 decimals; -0.000 (rounding residue) written as 0.000."""
    t = "%.3f" % v
    return "0.000" if t == "-0.000" else t


class Conversion(object):
    """Result of reading one file: point records, warnings, counters."""

    def __init__(self, fmt="?"):
        self.fmt = fmt
        self.info = []        # notes for the report (e.g. detected code position)
        self.records = []
        self.warnings = []
        self.stats = {"lines": 0, "points": 0, "polar": 0, "stations": 0,
                      "code_blocks": 0, "skipped": 0, "gsi8": 0, "gsi16": 0}

    def _warn(self, line_no, msg):
        self.warnings.append("line %d: %s" % (line_no, msg))

    def add(self, pid, x, y, z, code, line_no, source="coords"):
        self.records.append(Record(pid, x, y, z, code, line_no, source))
        if source == "station":
            self.stats["stations"] += 1
        else:
            self.stats["points"] += 1
            if source == "polar":
                self.stats["polar"] += 1

    def skip(self, line_no, msg):
        self.stats["skipped"] += 1
        self._warn(line_no, msg)

    def rows(self):
        """point_ID, x, y, z, code as text: 3 decimals, '---' for no code
        (the empty code of AS4CAD and AS4QGIS)."""
        for r in self.records:
            yield [_clean(r.pid), _f3(r.x), _f3(r.y), _f3(r.z), _clean(r.code) or "---"]


class GsiConverter(Conversion):
    """
    Reads GSI lines and collects point records.

    code_blocks:  how free code lines (word 41, no word 11) are assigned
                  'before' - to the next measurement only
                  'after'  - to the previous measurement
                  'sticky' - to every following measurement until the next
                             code block
                  'none'   - ignored
                  A point's own word 71 always wins over a code block.
    as4_pad:      restore 10-character ArchSurv IDs (see the manual)
    station:      (E, N, H) fallback station for polar lines, if the file
                  has no 84/85/86 words
    hi, hr:       fallback instrument / reflector height
    """

    def __init__(self, code_blocks="before", as4_pad=True,
                 station=None, hi=0.0, hr=0.0, polar=True):
        if code_blocks not in CODE_BLOCK_MODES:
            raise ValueError("code_blocks must be one of %s" % (CODE_BLOCK_MODES,))
        self.code_blocks = code_blocks
        self.as4_pad = as4_pad
        self.st_e, self.st_n, self.st_h = (station if station else (None, None, None))
        self.hi = hi
        self.hr = hr
        # polar fallback: off for files that carry 81/82/83 themselves - there,
        # lines without coordinates are setup/resection measurements whose
        # Hz is not yet oriented, so computing them would give wrong points
        self.polar = polar
        Conversion.__init__(self, "Leica GSI")
        self._pending_code = ""
        self._sticky_code = ""
        self._feet_warned = False

    # -- helpers -----------------------------------------------------------

    def _len(self, w, line_no):
        if w.unit in FEET_UNITS and not self._feet_warned:
            self._warn(line_no, "values are in feet - written unchanged, not converted to metres")
            self._feet_warned = True
        return w.length()

    # -- main entry ----------------------------------------------------------
    def feed(self, line, line_no):
        line = line.strip()
        if not line:
            return
        self.stats["lines"] += 1
        words = parse_line(line)
        if not words:
            self.stats["skipped"] += 1
            self._warn(line_no, "not a GSI line, skipped: %s" % line[:40])
            return
        if any(len(w.data) == 16 for w in words.values()):
            self.stats["gsi16"] += 1
        else:
            self.stats["gsi8"] += 1

        try:
            # ---- free code block (41 without 11) ----
            if "41" in words and "11" not in words:
                self._code_block(words["41"].text(), line_no)
                return

            if "11" not in words:
                self.stats["skipped"] += 1
                self._warn(line_no, "no point ID (word 11), skipped")
                return

            w11 = words["11"]
            raw_pid = w11.text() or "0"
            # measurement IDs get the ArchSurv padding back; station IDs stay as they are
            pid = restore_as4_id(raw_pid) if self.as4_pad else raw_pid
            truncated = w11.is_gsi8 and not w11.data.startswith("0")

            # ---- station / instrument / reflector heights ----
            is_station_line = False
            if "84" in words and "85" in words:
                self.st_e = self._len(words["84"], line_no)
                self.st_n = self._len(words["85"], line_no)
                is_station_line = True
            if "86" in words:
                self.st_h = self._len(words["86"], line_no)
                is_station_line = True
            if "88" in words:
                self.hi = self._len(words["88"], line_no)
            if "87" in words:
                self.hr = self._len(words["87"], line_no)

            own_code = words["71"].text() if "71" in words else ""

            # ---- coordinates: 81/82/83 first ----
            if "81" in words and "82" in words:
                x = self._len(words["81"], line_no)
                y = self._len(words["82"], line_no)
                if "83" in words:
                    z = self._len(words["83"], line_no)
                else:
                    z = 0.0
                    self._warn(line_no, "no elevation (word 83) for %s, z = 0" % pid)
                self._add_point(pid, x, y, z, own_code, line_no, "coords", truncated, raw_pid)
                return

            # ---- fallback: polar measurement + known station ----
            has_dist = "31" in words or "32" in words
            if "21" in words and "22" in words and has_dist:
                if not self.polar:
                    self.stats["skipped"] += 1
                    self._warn(line_no, "%s has no coordinates (setup/control measurement in a "
                                        "file with 81-83), skipped" % pid)
                    return
                if self.st_e is None or self.st_n is None:
                    self.st_e, self.st_n = 0.0, 0.0
                    self.st_h = self.st_h if self.st_h is not None else 0.0
                    self.info.append("WARNING: no station in the file - points computed from a "
                                     "station at 0/0/0 (local coordinates)")
                hz = words["21"].angle_rad()
                v = words["22"].angle_rad()
                if "31" in words:
                    sd = self._len(words["31"], line_no)
                    hd = sd * math.sin(v)
                    dz = sd * math.cos(v)
                else:
                    hd = self._len(words["32"], line_no)
                    s = math.sin(v)
                    dz = hd * math.cos(v) / s if abs(s) > 1e-12 else 0.0
                x = self.st_e + hd * math.sin(hz)
                y = self.st_n + hd * math.cos(hz)
                z = (self.st_h or 0.0) + self.hi + dz - self.hr
                if self.st_h is None:
                    self.st_h = 0.0
                    self.info.append("WARNING: station height unknown - heights relative to 0")
                self._add_point(pid, x, y, z, own_code, line_no, "polar", truncated, raw_pid)
                return

            # ---- station record without measurement ----
            if is_station_line:
                if self.st_e is not None and self.st_n is not None:
                    self.add(raw_pid, self.st_e, self.st_n, self.st_h if self.st_h is not None else 0.0,
                             own_code or "station", line_no, "station")
                return

            self.stats["skipped"] += 1
            self._warn(line_no, "%s has no coordinates (81/82) and no polar data, skipped" % pid)
        except ValueError as exc:
            self.stats["skipped"] += 1
            self._warn(line_no, "could not read value (%s), skipped" % exc)

    def _code_block(self, code, line_no):
        self.stats["code_blocks"] += 1
        mode = self.code_blocks
        if mode == "before":
            self._pending_code = code
        elif mode == "sticky":
            self._sticky_code = code
        elif mode == "after":
            for rec in reversed(self.records):
                if rec.source != "station":
                    if not rec.code:
                        rec.code = code
                    break

    def _add_point(self, pid, x, y, z, code, line_no, source, truncated, raw_pid):
        if truncated:
            self._warn(line_no, "point ID '%s' uses all 8 GSI8 characters - may be cut off, "
                                "written as '%s' (ArchSurv IDs need GSI16)" % (raw_pid, pid))
        if not code:
            if self.code_blocks == "before" and self._pending_code:
                code = self._pending_code
            elif self.code_blocks == "sticky":
                code = self._sticky_code
        if self.code_blocks == "before":
            self._pending_code = ""
        self.add(pid, x, y, z, code, line_no, source)


def _clean(text):
    """Delimiter characters inside an ID or code would shift the columns of the list."""
    for ch in (",", ";", "|", "\t"):
        text = text.replace(ch, "_")
    return text


def has_coordinate_words(lines):
    """True if any line carries word 81 (target easting)."""
    for line in lines:
        for tok in line.split():
            if tok.lstrip("*").startswith("81"):
                return True
    return False


def _simulate_codes(events, mode):
    """Assign code lines to measurements like GsiConverter does -> [(pid, code)]."""
    out = []
    pending = ""
    sticky = ""
    for ev in events:
        if ev[0] == "C":
            if mode == "before":
                pending = ev[1]
            elif mode == "sticky":
                sticky = ev[1]
            elif mode == "after":
                if out and not out[-1][1]:
                    out[-1] = (out[-1][0], ev[1])
            continue
        pid, own = ev[1], ev[2]
        code = own
        if not code:
            if mode == "before":
                code = pending
            elif mode == "sticky":
                code = sticky
        if mode == "before":
            pending = ""
        out.append((pid, code))
    return out


# a complete ArchSurv ID: 4-6 digits, 1 letter, 2-digit shape type,
# 3- to 6-digit sequence number (0037A03005, 12345A71078453)
AS4_FULL = re.compile(r"^(\d{4,6})[A-Za-z]\d{5,8}$")


def detect_code_mode(lines, as4_pad=True):
    """
    Where do the codes sit? Returns (mode, explanation).
    Code lines (41) are tried as belonging to the next measurement (before),
    the previous one (after) or all following ones (sticky). The mode under
    which each ArchSurv feature (the digits before the letter) gets the fewest different
    codes wins; ties go to 'before'.
    """
    events = []
    own_codes = 0
    for line in lines:
        words = parse_line(line.strip())
        if not words:
            continue
        if "41" in words and "11" not in words:
            events.append(("C", words["41"].text()))
        elif "11" in words and (("81" in words and "82" in words) or
                                ("21" in words and ("31" in words or "32" in words))):
            pid = words["11"].text() or "0"
            if as4_pad:
                pid = restore_as4_id(pid)
            own = words["71"].text() if "71" in words else ""
            if own:
                own_codes += 1
            events.append(("M", pid, own))
    ncode = sum(1 for e in events if e[0] == "C")
    if ncode == 0:
        if own_codes:
            return "before", "codes are in the measurement line itself (word 71)"
        return "before", "no codes in this file"
    order = ("before", "after", "sticky")
    scores = {}
    for mode in order:
        feats = {}
        for pid, code in _simulate_codes(events, mode):
            m = AS4_FULL.match(pid)
            if m:
                feats.setdefault(m.group(1), set()).add(code)
        scores[mode] = sum(len(v) - 1 for v in feats.values())
    best = min(order, key=lambda m: (scores[m], order.index(m)))
    if scores["before"] == scores["after"] == scores["sticky"]:
        return "before", ("code lines (41) found, but their position cannot be decided from the "
                          "IDs - 'before' used; check and choose by hand if needed")
    label = {"before": "code lines (41) stand BEFORE their measurement",
             "after": "code lines (41) stand AFTER their measurement",
             "sticky": "a code line (41) applies to all following measurements"}[best]
    return best, "%s (detected; features with mixed codes: before %d, after %d, sticky %d)" % (
        label, scores["before"], scores["after"], scores["sticky"])


def split_blocks(lines):
    """Some instruments write several GSI blocks into one line. A block starts
    with word 11 or 41 -> [(line number, block text)]."""
    out = []
    for no, line in enumerate(lines, 1):
        cur = []
        for tok in line.split():
            w = parse_word(tok)
            if cur and w is not None and w.wi in ("11", "41"):
                out.append((no, " ".join(cur)))
                cur = []
            cur.append(tok)
        out.append((no, " ".join(cur)))
    return out


def convert_lines(lines, polar="auto", code_blocks="auto", **kwargs):
    """Convert GSI lines. polar: 'auto' (only if the file has no 81-83), True or False.
    code_blocks: 'auto' (detect) or one of CODE_BLOCK_MODES."""
    blocks = split_blocks(lines)
    lines = [b for _, b in blocks]
    if polar == "auto":
        polar = not has_coordinate_words(lines)
    note = None
    if code_blocks == "auto":
        code_blocks, note = detect_code_mode(lines, kwargs.get("as4_pad", True))
    conv = GsiConverter(polar=polar, code_blocks=code_blocks, **kwargs)
    if note:
        conv.info.append("codes: " + note)
    else:
        conv.info.append("codes: code lines (41) assigned as '%s' (set by user)" % code_blocks)
    for no, block in blocks:
        conv.feed(block, no)
    return conv


def write_as4_csv(conv, path):
    """Write the ArchSurv point list with header row. Returns the number of rows."""
    rows = list(conv.rows())
    with open(path, "w", encoding="utf-8", newline="") as fh:
        fh.write("point_ID,x,y,z,code\n")
        fh.writelines(",".join(row) + "\n" for row in rows)
    return len(rows)


# =========================================================================
# further formats - written from the manufacturers' format descriptions
# =========================================================================

def _num(text):
    """float from text with '.' or ',' as decimal sign; None if not a number."""
    t = text.strip().replace(",", ".")
    try:
        return float(t)
    except ValueError:
        return None


def dms_to_rad(value):
    """Packed sexagesimal DDD.MMSSss (e.g. 86.0133 = 86 deg 01' 33") -> radians."""
    neg = value < 0
    v = abs(value)
    deg = int(v)
    rest = round((v - deg) * 100.0, 8)
    mins = int(rest)
    secs = (rest - mins) * 100.0
    r = math.radians(deg + mins / 60.0 + secs / 3600.0)
    return -r if neg else r


def gon_to_rad(value):
    return value * math.pi / 200.0


# ---- Leica IDX (IDEX), POINTS table -----------------------------------------
# Rows of CLASS MEAS are measurements. Rows of CLASS FIX are known points and
# stations; the instrument also writes setup copies there, so per ID only the
# last FIX row counts, and FIX points that were measured are not written twice.
# Sub-tables inside POINTS (THEMINFO, ANNOTATIONS ...) are skipped.
def read_idx(lines):
    conv = Conversion("Leica IDX")
    cols = None
    sub = False
    meas, fix = [], {}
    for no, line in enumerate(lines, 1):
        t = line.strip()
        if not t:
            continue
        conv.stats["lines"] += 1
        up = t.upper()
        if cols is None:
            if up.startswith("POINTS") and "(" in t:
                cols = [c.strip().upper() for c in t[t.index("(") + 1:t.rindex(")")].split(",")]
            continue
        if up.startswith("END POINTS"):
            cols = None
            continue
        if not t[0].isdigit():
            sub = not up.startswith("END ")      # a sub-table starts or ends
            continue
        if sub:
            continue
        rec = dict(zip(cols, [f.strip().strip('"') for f in t.rstrip(";").split(",")]))
        pid = rec.get("POINTID", "")
        e, n, z = (_num(rec.get(k, "")) for k in ("EAST", "NORTH", "ELEVATION"))
        if e is None or n is None:
            conv.skip(no, "%s has no coordinates in the IDX, skipped" % (pid or "?"))
            continue
        row = (pid, e, n, z if z is not None else 0.0, rec.get("CODE", ""), no)
        if rec.get("CLASS", "MEAS").upper() == "FIX":
            fix[pid] = row
        else:
            meas.append(row)
    measured = set(r[0] for r in meas)
    rows = meas + [(p, e, n, z, c or "station", no, "station")
                   for p, e, n, z, c, no in fix.values() if p not in measured]
    for r in sorted(rows, key=lambda r: r[5]):
        conv.add(*r)
    if not rows and not conv.warnings:
        conv.info.append("no POINTS table found")
    return conv


# ---- Sokkia SDR33 -------------------------------------------------------------
# Fixed fields of 16 characters after the 4-character record type (SDR33 =
# "Alpha 14" point names; SDR2x has 4-digit names and narrower fields).
# Layout as listed in the SDR33 record tables of the Nikon DTM-350 manual:
#   00NM header: col 41 angle unit (1 deg, 2 gon, 4 mil), col 45 coordinate
#                order (1 NEZ, 2 ENZ)
#   02xx station: id, N, E, elevation, instrument height, description
#   03NM target height        07xx backsight: stn, bs point, bs azimuth, h. circle
#   08xx coordinates: id, N, E, elevation, code (N/E swapped when col 45 = 2)
#   09xx observation: stn, point, slope dist., vertical angle, h. angle, code
def read_sdr33(lines):
    conv = Conversion("Sokkia SDR33")
    enz = False
    ang_unit = "1"
    va_zenith = True
    station = None        # (id, e, n, z, hi)
    orient = None         # radians to add to the horizontal circle
    bs_point = None
    ht = 0.0
    obs_deg = 0
    f = lambda raw, i: raw[4 + 16 * i:20 + 16 * i].strip()
    for no, line in enumerate(lines, 1):
        raw = line.rstrip("\r\n")
        if not raw.strip():
            continue
        conv.stats["lines"] += 1
        rt = raw[:2]
        if rt == "00":
            ang_unit = raw[40:41] or "1"
            enz = raw[44:45] == "2"
            continue
        if rt == "01":
            va_zenith = raw[50:51] != "2"
            continue
        if rt == "03":
            ht = _num(f(raw, 0)) or 0.0
            continue
        if rt not in ("02", "07", "08", "09"):
            continue
        if rt in ("02", "08") and len(raw.rstrip()) < 52:
            conv.skip(no, "short record - looks like SDR2x (4-digit point IDs); "
                          "set the instrument to SDR33 output, skipped")
            continue
        if rt in ("02", "08"):
            pid = f(raw, 0)
            a1, a2, z = _num(f(raw, 1)), _num(f(raw, 2)), _num(f(raw, 3))
            n, e = (a2, a1) if enz else (a1, a2)
            if n is None or e is None:
                conv.skip(no, "%s: coordinates not readable, skipped" % pid)
                continue
            z = z if z is not None else 0.0
            if rt == "08":
                conv.add(pid, e, n, z, f(raw, 4), no)
            else:
                hi = _num(f(raw, 4)) or 0.0
                station, orient, bs_point = (pid, e, n, z, hi), None, None
                conv.add(pid, e, n, z, f(raw, 5) or "station", no, "station")
            continue
        unit = {"2": gon_to_rad, "4": lambda v: v * math.pi / 3200.0}.get(ang_unit)
        if rt == "07":
            bs_point = f(raw, 1)
            bsaz, circ = _num(f(raw, 2)), _num(f(raw, 3))
            if unit and bsaz is not None and circ is not None:
                orient = unit(bsaz) - unit(circ)
            continue
        # 09: observation
        stn, pt = f(raw, 0), f(raw, 1)
        if unit is None:
            obs_deg += 1
            continue
        if station is None or station[0] != stn:
            conv.skip(no, "%s: observation from station %s without station record, skipped" % (pt, stn))
            continue
        if pt == bs_point:
            conv.skip(no, "%s: backsight observation, not written as a point" % pt)
            continue
        sd, va, ha = _num(f(raw, 2)), _num(f(raw, 3)), _num(f(raw, 4))
        if None in (sd, va, ha):
            conv.skip(no, "%s: incomplete observation, skipped" % pt)
            continue
        v = unit(va) if va_zenith else math.pi / 2.0 - unit(va)
        az = unit(ha) + (orient or 0.0)
        _, e0, n0, z0, hi = station
        hd = sd * math.sin(v)
        conv.add(pt, e0 + hd * math.sin(az), n0 + hd * math.cos(az),
                 z0 + hi + sd * math.cos(v) - ht, f(raw, 5), no, "polar")
    if obs_deg:
        conv.info.append("%d observation(s) (09) in degrees not computed - set the angle unit "
                         "to gon or export coordinates (08 records)" % obs_deg)
    conv.info.append("coordinate order %s" % ("ENZ" if enz else "NEZ"))
    return conv


# ---- Nikon RAW V2.00 ------------------------------------------------------------
def read_nikon_raw(lines):
    conv = Conversion("Nikon RAW")
    order = "NEZ"
    gons = False
    ha_is_azimuth = False
    va_zenith = True
    known = {}            # point number -> (e, n, z)
    st = None             # (e, n, z, hi, orientation offset in rad)
    for no, line in enumerate(lines, 1):
        t = line.strip()
        if not t:
            continue
        conv.stats["lines"] += 1
        f = [x.strip() for x in t.split(",")]
        rt = f[0].upper()
        if rt == "CO":
            txt = ",".join(f[1:]).lower()
            if txt.startswith("coord order:"):
                order = txt.split(":", 1)[1].strip().upper() or "NEZ"
                if order in ("XYZ", "YXZ"):
                    # Nikon label setting: X = north, Y = east (assumed, see manual)
                    conv.info.append("coordinate label %s read as %s (X = north)"
                                     % (order, "NEZ" if order == "XYZ" else "ENZ"))
                    order = "NEZ" if order == "XYZ" else "ENZ"
            elif txt.startswith("angle units:"):
                gons = "gon" in txt or "grad" in txt
            elif txt.startswith("ha raw data:"):
                ha_is_azimuth = "azimuth" in txt
            elif txt.startswith("zero va:"):
                va_zenith = "zenith" in txt
            continue
        ang = (lambda v: gon_to_rad(v)) if gons else (lambda v: dms_to_rad(v))
        if rt in ("UP", "MP", "CC", "RE"):
            vals = [_num(x) for x in f[3:6]] if len(f) >= 6 else [None]
            if None in vals:
                conv.skip(no, "%s record without readable coordinates, skipped" % rt)
                continue
            c = dict(zip(order[:3], vals))
            pt = f[1]
            known[pt] = (c.get("E"), c.get("N"), c.get("Z", 0.0))
            conv.add(pt, c.get("E"), c.get("N"), c.get("Z", 0.0), f[6] if len(f) > 6 else "", no)
            continue
        if rt == "ST":
            # ST,stn,(id),bs,(id),hi,bs azimuth,bs h.angle
            stn = f[1] if len(f) > 1 else ""
            hi = _num(f[5]) if len(f) > 5 else 0.0
            bsaz = _num(f[6]) if len(f) > 6 else None
            bsha = _num(f[7]) if len(f) > 7 else None
            if stn not in known:
                # the instrument itself records a new station as 0/0/0
                known[stn] = (0.0, 0.0, 0.0)
                conv.info.append("WARNING: station %s has no coordinates - set to 0/0/0 like the "
                                 "instrument does (local coordinates)" % stn)
            off = 0.0
            if not ha_is_azimuth and bsaz is not None and bsha is not None:
                off = ang(bsaz) - ang(bsha)
            st = known[stn] + ((hi or 0.0), off)
            conv.add(stn, known[stn][0], known[stn][1], known[stn][2], "station", no, "station")
            continue
        if rt == "F1":
            conv.skip(no, "F1 (station setup shot) not written as a point")
            continue
        if rt in ("SS", "CP"):
            # SS,pt,ht,sd,ha,va,time,code   CP,pt,(id),ht,sd,ha,va,time,code
            # (the time can be missing: SS,pt,ht,sd,ha,va,code)
            g = f if rt == "SS" else f[:2] + f[3:]
            g = g + [""] * (8 - len(g))
            if not g[7] and ":" not in g[6]:
                g[6], g[7] = "", g[6]
            pt = g[1] or "?"
            ht, sd, ha, va = (_num(x) for x in g[2:6])
            if st is None or None in (sd, ha, va):
                conv.skip(no, "%s %s: no station or incomplete values, skipped" % (rt, pt))
                continue
            e0, n0, z0, hi, off = st
            az = ang(ha) + off
            v = ang(va)
            if not va_zenith:
                v = math.pi / 2.0 - v
            hd = sd * math.sin(v)
            p = (e0 + hd * math.sin(az), n0 + hd * math.cos(az), (z0 or 0.0) + hi + sd * math.cos(v) - (ht or 0.0))
            known[pt] = p
            conv.add(pt, p[0], p[1], p[2], g[7], no, "polar")
            continue
    conv.info.append("angles read as %s, coordinate order %s" % ("gon" if gons else "DDD.MMSS", order))
    return conv


# ---- Carlson RW5 (SurvCE / SurvPC, Spectra Survey Pro style) --------------------
_RW5_KEYS = ("--", "OP", "FP", "BP", "BS", "BC", "AR", "AZ", "ZE", "SD", "HD", "HI", "HR",
             "PN", "EL", "UN", "AU", "N", "E")


def _rw5_fields(parts):
    d = {}
    for p in parts:
        p = p.strip()
        for k in _RW5_KEYS:
            if p.upper().startswith(k):
                d[k] = p[len(k):].strip()
                break
    return d


def read_rw5(lines):
    conv = Conversion("Carlson RW5")
    gons = False
    known = {}
    occ = None            # (e, n, z) of the occupied point
    hi = hr = 0.0
    bs_az = bc = 0.0
    sets = 0
    for no, line in enumerate(lines, 1):
        t = line.strip()
        if not t:
            continue
        conv.stats["lines"] += 1
        parts = t.split(",")
        rt = parts[0].strip().upper()
        d = _rw5_fields(parts[1:])
        ang = gon_to_rad if gons else dms_to_rad
        if rt == "MO":
            gons = d.get("AU", "0") == "1"
            if d.get("UN", "1") in ("0", "2"):
                conv.info.append("distances in feet - written unchanged")
        elif rt in ("OC", "SP"):
            pt = d.get("OP") or d.get("PN") or "?"
            n, e, z = _num(d.get("N", "")), _num(d.get("E", "")), _num(d.get("EL", "0"))
            if n is None or e is None:
                conv.skip(no, "%s %s without coordinates, skipped" % (rt, pt))
                continue
            known[pt] = (e, n, z or 0.0)
            if rt == "OC":
                occ = known[pt]
                conv.add(pt, e, n, z or 0.0, d.get("--", "") or "station", no, "station")
            else:
                conv.add(pt, e, n, z or 0.0, d.get("--", ""), no)
        elif rt == "LS":
            if "HI" in d:
                hi = _num(d["HI"]) or 0.0
            if "HR" in d:
                hr = _num(d["HR"]) or 0.0
        elif rt == "BK":
            if d.get("OP") in known:
                occ = known[d["OP"]]
            bp = known.get(d.get("BP", ""))
            if occ is not None and bp is not None and (bp[0], bp[1]) != (occ[0], occ[1]):
                # back point known: azimuth from the coordinates (BS only "when
                # the back point is not defined", Carlson RW5 description)
                bs_az = math.atan2(bp[0] - occ[0], bp[1] - occ[1])
            else:
                bs_az = ang(_num(d.get("BS", "0")) or 0.0)
            bc = ang(_num(d.get("BC", "0")) or 0.0)
        elif rt in ("SS", "TR"):
            pt = d.get("FP", "?")
            if d.get("OP") in known:
                occ = known[d["OP"]]
            if occ is None:
                conv.skip(no, "%s %s: no occupied point with coordinates, skipped" % (rt, pt))
                continue
            if "AZ" in d:
                az = ang(_num(d["AZ"]) or 0.0)
            elif "AR" in d:
                az = bs_az + ang(_num(d["AR"]) or 0.0) - bc
            else:
                conv.skip(no, "%s %s: no AZ/AR angle, skipped" % (rt, pt))
                continue
            ze = _num(d.get("ZE", ""))
            sd = _num(d.get("SD", ""))
            hd = _num(d.get("HD", ""))
            if ze is None or (sd is None and hd is None):
                conv.skip(no, "%s %s: zenith or distance missing, skipped" % (rt, pt))
                continue
            v = ang(ze)
            if sd is not None:
                hd_, dz = sd * math.sin(v), sd * math.cos(v)
            else:
                s = math.sin(v)
                hd_, dz = hd, (hd * math.cos(v) / s if abs(s) > 1e-12 else 0.0)
            e0, n0, z0 = occ
            p = (e0 + hd_ * math.sin(az), n0 + hd_ * math.cos(az), z0 + hi + dz - hr)
            known[pt] = p
            conv.add(pt, p[0], p[1], p[2], d.get("--", ""), no, "polar")
        elif rt in ("BD", "BR", "FD", "FR"):
            sets += 1
    if sets:
        conv.info.append("%d angle-set record(s) (BD/BR/FD/FR) not used" % sets)
    conv.info.append("angles read as %s" % ("gon" if gons else "DDD.MMSS"))
    return conv


# ---- delimited text (CSV/TXT/ASC from Trimble, Topcon, Hilti, Leica ASCII ...) --
_HEAD = {
    "pid": ("point_id", "pointid", "point id", "point", "pt", "pnt", "name", "punkt", "punktnummer",
            "pnr", "id", "number", "nr"),
    "e": ("e", "east", "easting", "ost", "rechtswert", "rw", "x", "lon", "long", "longitude", "lng", "laenge"),
    "n": ("n", "north", "northing", "nord", "hochwert", "hw", "y", "lat", "latitude", "breite"),
    "z": ("z", "h", "elev", "elevation", "height", "hoehe", "alt"),
    "code": ("code", "desc", "description", "beschreibung", "attribut", "attribute", "label", "remark"),
}
COLUMN_ORDERS = ("PENZD", "PNEZD")


def _split_text(line):
    for d in ("\t", ";", "|", ","):
        parts = [p.strip().strip('"') for p in line.split(d)]
        parts = [p for p in parts if p != ""] if d == "\t" else parts
        if len(parts) > 1:
            return parts
    return line.split()


def read_text(lines, order="PENZD"):
    conv = Conversion("delimited text")
    idx = None            # column index per role
    other = 0
    for no, line in enumerate(lines, 1):
        t = line.strip()
        if not t:
            continue
        conv.stats["lines"] += 1
        parts = _split_text(t)
        if idx is None and len(parts) >= 3 and sum(_num(p) is None for p in parts) >= 3:
            low = [p.lower() for p in parts]
            m = {}
            for role, names in _HEAD.items():
                for i, h in enumerate(low):
                    if h in names and i not in m.values():
                        m[role] = i
                        break
            if "e" in m and "n" in m:
                idx = m
                conv.info.append("columns taken from the header row: " +
                                 ", ".join("%s=%s" % (k, parts[v]) for k, v in sorted(m.items())))
                if low[m["e"]] == "x":
                    conv.info.append("header X/Y read as X = easting, Y = northing (GIS convention)")
                continue
        if idx is None:
            pos = {"P": 0, "E": 1, "N": 2, "Z": 3, "D": 4} if order == "PENZD" else \
                  {"P": 0, "N": 1, "E": 2, "Z": 3, "D": 4}
            use = {"pid": pos["P"], "e": pos["E"], "n": pos["N"], "z": pos["Z"], "code": pos["D"]}
        else:
            use = idx
        if len(parts) < 3:
            other += 1
            continue
        get = lambda role: parts[use[role]] if role in use and use[role] < len(parts) else ""
        e, n = _num(get("e")), _num(get("n"))
        z = _num(get("z")) if get("z") else 0.0
        if e is None or n is None:
            other += 1
            continue
        conv.add(get("pid"), e, n, z if z is not None else 0.0, get("code"), no)
    if other:
        conv.info.append("%d line(s) without coordinates ignored (headers, titles)" % other)
    if idx is None:
        conv.info.append("column order %s (P=point, E=east, N=north, Z=height, D=code)" % order)
    return conv


# ---- format detection ---------------------------------------------------------------
FORMATS = ("auto", "gsi", "idx", "sdr33", "nikon", "rw5", "text")
FORMAT_NAMES = {"gsi": "Leica GSI", "idx": "Leica IDX", "sdr33": "Sokkia SDR33",
                "nikon": "Nikon RAW", "rw5": "Carlson RW5", "text": "delimited text"}


# ---- format guide (shared by the manuals of the desktop app and the QGIS tool) ----
FORMAT_GUIDE = (
    {"name": "Leica GSI8 / GSI16", "ext": ".gsi",
     "devices": "Leica TS02-TS16, FlexLine, TPS400-1200, Builder",
     "export": "Export as GSI16 on the instrument - GSI8 cuts IDs to 8 characters.",
     "example": ["*11....+0000020230302_01 84...0-0000000053990286 85...0+0000000363798597 ...",
                 "*410001+00000000000000GN 42....+0000000000000000 ...",
                 "*110002+0000002781A03001 21.322+... 31...0+... 81...0-0000000053991616",
                 "        82...0+0000000363788768 83...0+0000000000194542"],
     "reads": "11 point ID, 81/82/83 east/north/height, 71 or a 41 code line = code, "
              "84/85/86 + 88 station. Lines with only angles and distances are computed "
              "from the station when the file has no 81-83 at all.",
     "source": "Leica Geosystems: GSI ONLINE for Leica TPS (word index table, units); "
               "checked with TS06 exports (GSI16 = TS06 ASC = IDX, within 1 mm) and GSI8/GSI16 "
               "files of other Leica instruments."},
    {"name": "Leica IDX", "ext": ".idx",
     "devices": "Leica TS06 and other FlexLine / Builder instruments",
     "export": "IDX export on the instrument.",
     "example": ["DATABASE",
                 "  POINTS (PointNo, PointID, East, North, Elevation, Code, Date, CLASS)",
                 "    41943071, \"2781A03001\", -53991.615931, 363788.767626, 194.541668, \"GN\", ..."],
     "reads": "the POINTS table; the column list in brackets says which column is what.",
     "source": "TS06 exports (no public Leica description found)."},
    {"name": "Sokkia SDR33", "ext": ".sdr",
     "devices": "Sokkia CX, iM, FX, SET series; SDR33 field book",
     "export": "Output format SDR33 (not SDR2x - 4-digit point names).",
     "example": ["00NMSDR33 V04-04.02 000002-Mar-23 08:00 213111",
                 "02TP20230302_01          363798.5970     -53990.2860        196.1790          1.5000",
                 "07TP20230302_01     PP33                     84.6264        134.1363",
                 "08TP2781A03001           363788.7680     -53991.6160        194.5420GN",
                 "09F120230302_01     2781A03001               10.0873        111.6586        258.0723GN"],
     "reads": "fixed fields of 16 characters: 08 coordinates (N, E, height, code), 02 station, "
              "07 backsight, 03 target height, 09 observations (slope distance, vertical angle, "
              "horizontal angle) computed in gon or mil. Header column 45: 1 = NEZ, 2 = ENZ. "
              "Observations in degrees are reported, not computed.",
     "source": "SDR33 record tables in the Nikon DTM-350 manual; output options in the "
               "Sokkia CX and iM manuals; checked with an SDR33 file of a Sokkia SET5F."},
    {"name": "Nikon RAW V2.00", "ext": ".raw",
     "devices": "Nikon DTM, NPL, Nivo series",
     "export": "Download in Nikon RAW format.",
     "example": ["CO,Angle Units: Gons",
                 "CO,Coord Order: NEZ",
                 "UP,20230302_01,,363798.5970,-53990.2860,196.1790,STN",
                 "ST,20230302_01,,PP33,,1.5000,84.62640,163.21711",
                 "SS,2781A03001,1.3000,10.0873,287.15305,111.65860,08:01:00,GN"],
     "reads": "UP/MP/CC/RE coordinates (order from the CO header), ST station, SS/CP "
              "observations (target height, slope distance, Hz, V, time, code) in gon or "
              "DDD.MMSS. F1 backsight shots are not written.",
     "source": "Nikon DTM-350 and NPL-632 manuals (record descriptions). "
               "Checked with files of a Nikon DTM-330, NPL-350 and NPL-352 (traverses, Quick Station)."},
    {"name": "Carlson RW5", "ext": ".rw5",
     "devices": "Carlson SurvCE / SurvPC, MicroSurvey FieldGenius, Spectra Survey Pro",
     "export": "The raw file the data collector writes.",
     "example": ["MO,AD0,UN1,SF1.00000000,EC0,EO0.0,AU1",
                 "OC,OP20230302_01,N 363798.5970,E -53990.2860,EL196.1790,--STATION",
                 "BK,OP20230302_01,BPPP33,BS84.62640,BC78.59071",
                 "LS,HI1.5000,HR1.3000",
                 "SS,OP20230302_01,FP2781A03001,AR202.52665,ZE111.65860,SD10.0873,--GN"],
     "reads": "SP/OC coordinates, BK backsight, LS heights, SS/TR observations. AU0 = degrees "
              "DDD.MMSS, AU1 = gon. Direction = backsight azimuth + AR - BC. Angle sets "
              "BD/BR/FD/FR are not used.",
     "source": "Carlson: SurvCE / SurvPC raw data file format; TDS raw data specification. "
               "Checked with a Leica TPS1200 RW5 export and a SurvCE traverse file."},
    {"name": "Delimited text", "ext": ".csv .txt .asc",
     "devices": "Trimble Access, Topcon MAGNET / Pocket 3D, Hilti PROFIS Layout (POS total "
                "stations), GeoMax, Leica ASCII, TS06 ASC, GNSS receivers",
     "export": "Point name, coordinates, height, code - in any order with a header row; "
               "without header choose the column order.",
     "example": ["Point,Northing,Easting,Elevation,Code",
                 "2781A03001,363788.768,-53991.616,194.542,GN",
                 "2781A03001 -53991.616 363788.768 194.542 GN",
                 "2781A03001;-53991,616;363788,768;194,542;GN",
                 "      PP26        -54034.38772    363781.81969    206.133   --------"],
     "reads": "delimiter (tab ; | , space), decimal comma and header row are recognised. "
              "Without a header: point, east, north (PENZD) or point, north, east (PNEZD); "
              "Trimble's CSV default is north before east.",
     "source": "Trimble Access help (export and import formats); Topcon and Hilti help pages; "
               "TS06 ASC exports."},
)

def detect_format(lines, path=""):
    ext = os.path.splitext(path)[1].lower()
    sample = [l.strip() for l in lines if l.strip()][:60]
    if not sample:
        return "text"
    if any(l.upper() == "HEADER" for l in sample[:3]) and any("DATABASE" in l.upper() for l in lines):
        return "idx"
    gsi_like = sum(1 for l in sample if all(parse_word(t) for t in l.split()))
    if gsi_like >= max(1, len(sample) * 0.8):
        return "gsi"
    heads = [("--" if l.startswith("--") else l.split(",")[0].strip().upper()) for l in sample]
    if sum(h in ("CO", "ST", "SS", "UP", "MP", "CC", "RE", "CP", "F1", "SO") for h in heads) >= len(sample) * 0.8 \
            and (ext == ".raw" or any(l.upper().startswith("CO,") for l in sample)):
        return "nikon"
    if sum(h in ("MO", "JB", "OC", "BK", "LS", "SS", "SP", "TR", "BD", "BR", "FD", "FR", "--", "GPS", "GS")
           for h in heads) >= len(sample) * 0.8:
        return "rw5"
    if sum(1 for l in sample if re.match(r"^(0\d|1[0-3])[A-Z][A-Z0-9]", l)) >= len(sample) * 0.8 and \
            any(l[:2] in ("08", "09", "02", "00", "10") for l in sample):
        return "sdr33"
    return "text"


def _finish(conv, as4_pad=True, stations=True, as4_only=False):
    """Rules common to every format: restore ArchSurv IDs, empty codes, drop placeholders
    (x = y = z, e.g. 0/0/0), optional station rows, optional ArchSurv-only
    filter, warning for longitude/latitude."""
    keep = []
    filtered = 0
    for r in conv.records:
        is_station = r.source == "station"
        if as4_pad and not is_station:
            r.pid = restore_as4_id(r.pid)
        if not r.code.strip("- "):                 # e.g. '--------' = no code (TS06 ASC)
            r.code = ""
        why = None
        if r.x == r.y == r.z:
            why = "%s has the placeholder coordinates %s/%s/%s, skipped" % (r.pid, r.x, r.y, r.z)
            conv.stats["skipped"] += 1
        elif is_station and not stations:
            pass
        elif as4_only and not is_station and not AS4_FULL.match(_clean(r.pid)):
            why = "%s is not an ArchSurv point ID (such as 0000A00000), left out" % r.pid
            filtered += 1
        else:
            keep.append(r)
            continue
        if why:
            conv._warn(r.line_no, why)
        if is_station:
            conv.stats["stations"] -= 1
        else:
            conv.stats["points"] -= 1
            if r.source == "polar":
                conv.stats["polar"] -= 1
    conv.records = keep
    conv.warnings.sort(key=lambda w: int(w.split(":", 1)[0][5:]))
    if as4_only:
        conv.info.append("only ArchSurv IDs: %d point(s) left out" % filtered)
    pts = [r for r in keep if r.source != "station"]
    if pts and all(abs(r.x) <= 180 and abs(r.y) <= 90 for r in pts) and \
            max(r.x for r in pts) - min(r.x for r in pts) < 1.0 and \
            max(r.y for r in pts) - min(r.y for r in pts) < 1.0:
        conv.info.append("WARNING: all coordinates look like longitude/latitude in degrees. "
                         "ArchSurv needs projected coordinates in metres (e.g. EPSG:31256) - "
                         "export projected coordinates from the device or reproject in QGIS.")
    return conv


def read_any(path, fmt="auto", order="PENZD", as4_pad=True, stations=True,
             as4_only=False, **gsi_options):
    """Read any supported file and apply the common rules (_finish).
    gsi_options (code_blocks, polar, station, hi, hr) go to the GSI reader."""
    with open(path, "r", encoding="latin-1", newline=None) as fh:
        lines = fh.read().splitlines()
    if lines and lines[0].startswith("\u00ef\u00bb\u00bf"):   # UTF-8 byte order mark
        lines[0] = lines[0][3:]
    if fmt == "auto":
        fmt = detect_format(lines, path)
    if fmt == "gsi":
        conv = convert_lines(lines, as4_pad=as4_pad, **gsi_options)
    elif fmt == "idx":
        conv = read_idx(lines)
    elif fmt == "sdr33":
        conv = read_sdr33(lines)
    elif fmt == "nikon":
        conv = read_nikon_raw(lines)
    elif fmt == "rw5":
        conv = read_rw5(lines)
    else:
        conv = read_text(lines, order=order)
    return _finish(conv, as4_pad=as4_pad, stations=stations, as4_only=as4_only)


def summary_text(conv, src_name=""):
    s = conv.stats
    out = []
    head = "%s: %s, %d line(s) read" % (src_name or "file", conv.fmt, s["lines"])
    if conv.fmt == "Leica GSI":
        head += " (%d GSI16, %d GSI8)" % (s["gsi16"], s["gsi8"])
    out.append(head)
    out.append("  points written: %d%s" % (s["points"], " (of which %d computed from angles/distances)"
                                           % s["polar"] if s["polar"] else ""))
    if s["stations"]:
        out.append("  station records: %d" % s["stations"])
    if s["code_blocks"]:
        out.append("  code lines (41): %d" % s["code_blocks"])
    for note in conv.info:
        out.append("  " + note)
    if s["skipped"]:
        out.append("  skipped lines: %d" % s["skipped"])
    if conv.warnings:
        out.append("  warnings:")
        for w in conv.warnings:
            out.append("    " + w)
    return "\n".join(out)

# --- END CORE ---


LOGO_ICON_PNG = (
    "iVBORw0KGgoAAAANSUhEUgAAAE0AAABNCAYAAADjCemwAAATY0lEQVR42u2beXQc1ZXGv3vfq+qW"
    "ZFvGttgSsrBkggxhZjBJJoFIYrGDF0jOpBSycMgqLwTbstligkvFavAayOBgyHBIMmSiPlkNTs5A"
    "xtJMzmQWODMJuOPskLAk2Bh5k1VV7707f1R3qy0bUMuSgcTvnPqnu0531Ve/d+99330FHBlHxpFx"
    "ZBwZR8aR8ToZYRgyAMz87MLVszoWXQMAQRAoAEDQrQCAl267VC/509kAgG5Rf9GClcShCy/vPH3O"
    "5Utl5tyFfR+4/NrJECGIEEJhAPCXbHu7Wrp9K6546qRM6ezzV3u8mhchSO2NEEB7fmOS7l0EImnp"
    "6lKIyKFbVLKmaStBntANkzbjiu0TEJF7LQinXg3KCoWCnd2x8Gyl9W3GGAvnCMRnnPKus+9/ZOUt"
    "uwEwercRit3Q5+x7XLz6ZUTpe+WC2x4A4NAKQm+v/MWQ1tzcLABggRuIsr8X56zn+xPJJotBJC09"
    "YBTaLQJwcvuUn6O/7wGaMOl9es/2BxCRQ3EqAUJ/EaIFQaCiKHKz5i2a4XleW5rEjgAFImWSWEA8"
    "74OLlx3X2xvZcqIAQOTn1mDXToP6yX+vlm6/C4V2ixDq1RKOXwXKyDm5WTI5ylOMxDmrPb9xoH/P"
    "tQCkWJxKKJBFKJSumPgYXPIIbGypbuJ8deW2WxCRQcdj+s9atDJlc+YuDjw/d6ZJE0vVMTWjzRHz"
    "Zy6eu+gthUK7C8OQUQRlWYNWwjmFgRdTyjV+Xnf+cTE2TEvR8aj35yoaNTc3SxCGvhHXJc4KcMDM"
    "InHOeZ5fn4pcl9FWLNPGdvWUzZLu/W94DRrJ7hT5xrW89LlLsGFailD0n51oLWGooihy+57b9TE/"
    "lz/VpKmjg2VuIpXGA45ZXTpz/qJTC4VCRht6GCARqLVgTbCWYAYc63FfVYufPh8RmcMp3OEQjXoB"
    "13LZZXkHe501qeAgmJXPhYhTns7BuuUV2qI2Cwi5cc99W+Kdv4TfoOFSB3Ee+RO+43X+4QxEZA7X"
    "qmHMRWtpCRWiyI3LN37Gy+VPssY4KtcaB5WNdBrHjlm3XzRvyd8UCgUXBAGjG4zotIQhq6B9AESw"
    "sQPROPEbN/lXPX8K2skiGHvheMwpa4W76KqrxgvoGmtSoZemrGqpIMJacerMjQCkublZ0A4HEUrt"
    "wNdlX9+T8PIMMGD2WSj/eEv+93HFL5vKMfB1K1pLmFFmd8XzvVzujdYYh5ejrDJHSaVx7LTWs2bN"
    "W3xOFEUuCNoZXT0Ka9+0j4jWQNcR4ASkFOJdhryGt6t807fR+fs6dEEgY1fD0RjaGIyuLpm+ZMlR"
    "ut/+gognl7ImD29hCut5HltjfjLt2InnRAAQdWV13YLnG3Q9b4XKHQ8TC4gYzhk0TNHof6Fgxk25"
    "BEVkmff1RFpLDxhEovptp+fnpzhr3XAFy1QTgIhEZDsABMUiASQIexTuOmYPgC/Ba6DsRADMGvte"
    "SNEwJfD2vvDxbJpu1q8f0cKQe3sjO6Nj8XFMdIVJ4pcP/geRjIjIWZsqzcuiKHKVb7paLSBkdHwP"
    "4r7tUD5DSsKBGEm/c3DXIHzCB3rcWMymMREtowKiyF2tvVyjOFfbxYtYL5dn69w3N961bkvZGUF5"
    "6RX2KKx44wvi3Hr44ylb/5dcm7RfKDexWfUfdzGiyCHcrF7zooVhyIVCwV08d9FbiLgjTWIHIlWT"
    "z0bENk1jJerm8mpi/1NaHSBkrazHQN9usFaVaUoEOCNw9uosi7a617xoxRJlqcj12vPqxTmpnbIc"
    "O2e/+uCGNVuDIOD9pieAzKQEY93RzwncvchNIEgVbcleR7nGaap/++yyofmaFa1M2fvnLm0mVpem"
    "ce2xDERs0nSf8r1b96esZIWXS4ktEEDIOl6LeNcesKqiDYA4wMl1CIWzc1+johWLUwmAsEuXa097"
    "EBlRLHPi7t34pdW/C4LuKspIQKWjmrY1k/8gkn51f9pIIdntKDfhnWrPjhmjTRuPro3dbmfNX3om"
    "a/WhNB5wINI1ZUxmNkmyi6FuA0CF5i1S7lDNmruo9eKF1/x45oKlbwZAYRhyhTbjViPePQDm6thW"
    "ossuGyTzNRrTnE0jVkoJarxIEav9HDuRux66e+0zQdDNiCLX3NwsYRiyE1nh5/PvhUlvHlzIl2Pb"
    "sb8Vm34Tucb9aYt3O/LHna2u3D59NGnj0W6WaK1npXHsCLVlTGKlTBK/OC5XvwYiVOgOXEsY6iiK"
    "3KN/3HWx5/vv2tO3IyGlLpm5YNFflxbyqkIbaAWSvTGIGYMPTEAKJO7a0aSNR7NZ4oCbiLjaxh4m"
    "ZOK07xNE7izceeu2lq4uBSJpBVxHR4cnYqNSFoZSWsFgeUWYiBwCMNY0bYUd+C5yExgi5ZpOId7l"
    "4NW36aU73pede+i08ejZ2Asv0J7XUmmWDF8xx0qxSeJtUPXrIEK9UWRbWjLKnqG6j3i53OmZcUm+"
    "iQccM188a/7SMwuFgs1iXqG0iPBXwPTbIaaAgD0A5gvZEz502ng0KAvDkI3gxv0D8HBrDIj2fBKS"
    "NQ+tX/FiS1eXAoDeVriWy8K8AMutMYOWEsGx1iw2XV75kVK7L1111P8hjb+X0QYzhLYL9JIdZ48G"
    "bXxolHWrwZiTe1c6tFkyDMqUUpzGA884T+6qUFaylMbX7fy05+dO2t9SIm3iAcdKz5kzr/Pdg7SV"
    "S1u6FWafDLm3jDYy148GbXxolGUlQRZzDtoseUXKlOcTgVb98M47d1UoQ2ZcOpFrbHqgcSlEworJ"
    "ukyE5uZmQYEsgm5lVjY9CpM8hPxBY9t0veRPh0wbHypleye/4aOeX445NVKmNafxwJNJv74HYcjV"
    "lNmdyQLPz53grBkao0CAMnHsWHsXzu5Y9HeZSRkoICj9troNNhnqFwqUBxAdcmzjkbfktkjQ2VkH"
    "J9dba4dlYx9AmfYIRCse/vrqvS0AQwS9XV32A5dfOxmEpSZN5KUW+0IQZiYHfGE/2kJhs2bSj5Hs"
    "7UFu/FDaUui6C9SSbecdCm18KC25/r3uE14ud4o16bBs7OoSI6Ms/tXegYn3lygzQaHAIJLU9C/W"
    "fq4pMy4P/jAIlNGm1P60lZvLrG4FyhFDLEQcvAYPuXEM4rZsuhw+0qgXcBd96qrxAll2sJgzHN2U"
    "9ogIN/XeHw209IARhlwIAjejY/FxAC8cjnFZjm0O0jWUNrty8sMS7/4PeA0MXafgj2M4s1kGdk63"
    "4yYtx+ZQY0uXHBbRyjHH6GSel8u/0VpTG2WA1Z7HaTzweP2Oif8cllzeoDiVQCQKskz7/oThGJcE"
    "qDSOndJ6+uz5nS0V2qaCstJH3QSdJ3Hm30XsLHPbhHPt7RMfRhcBbZHBUMtpTEQTod6uLjvr2muP"
    "AtFSkya1UyYCYkVEfEOhECU9ACMMqVBot3MWdJ5MTJ8ytRiXRELEsNYM0taeNVTsuEk/wkBfq719"
    "4vvsinGbsDnU5Vpvym9nvm/Kr88/BQJCWJsONZ0ctGcxR/r6F3q+f4xYa2unzGeTxo9OO7bx22Ep"
    "lrWUrsMZe6X2/Ppa7HECVJrETnt+68z5nW2DmRRARIlZOam3cnJbZCb/+sJpTb+a/g1VT70U080g"
    "CKYGNCaiZQZj4OYsXHgMCXVm+8mo5uxDTATmriiKXMnlrf52KyCoueAjEgIB1i6vXgsDIISbNSRQ"
    "Tb+YfkbTb2b8Ezv7X5RXl7gdiYNPHzh667nvQFBw6A7UqItWLLXQbIyrtZ9rdDU2S7I+pq/SNPm3"
    "TevXbSq5vBYAeqPIAkAyXt+TxvEzSmnOrNdhN29VmsROeV7rnHmLz63Q1h0wojZz9M9fPIuY/pd8"
    "/iiMsOxKLQBHddoTw58H1VazcS029uyOhW8iorkjaMkBIiRZPOuq+GFV37aEoX549eq9xLhbeR5B"
    "4EZCm3VukLag4CAgv2/PT11iH5dUDCC2NEOU7E4dfP7QMcULTsvODXnURCs3SyywTHu5BhkJZX6O"
    "rTEPb1q/dnM1ZeXR29VlAZCN5csmjl8kVgo1GJlVtLXMXrDkvCiKXNAeMHpa1NPv+c99IKwgn3TV"
    "LxIEjuq1tiIZbYUijYpoZcrmLOg8mZkvK9nYqmbKnBMGwqqHcAApLS2h+uF9d24DyYaSv2ZHQpsz"
    "ZnCV0NprEYK3u6O+JTvTrVSnuYpiJbtSIY+DyVunv324tPFwKTOpC7Xn5SXrZlMN1b/1c3m21nzv"
    "wQ1f/Ml+jd8ho7cVDgD5wl80abKTmEdGm/YGM2l7wGhtYZxWSASyEj4PbmXI7sNSvfYoddcOlzYe"
    "jo190dylzUrzh0fSkiMistakSvnhK54dRS4Iuvk7G9Y9J+Lu035uZLQRQYxZvh9tAmqoNw+4nclv"
    "Ka+41CnLaNuTOsrRR6ZsOf+U4dDGw9mXYZAuZ6UYglQAJ4AdzgFB4uVyLM59c+P6VT97Ocqq7SYA"
    "BOWtS9OkHyOkbb+6rRTbnnpr74AI3Y68oqrfJDg4qvd8Erl6OLTxK8QyO+eZPW9WSn+YiJTO+TnP"
    "99Wwj3w+Z4wZ8HyvC2HIhQO2FxwMtsgFQcCb7lr9FMTd540ybf5A7muuL3mScmowtklGGzz18aZf"
    "tp30SrTpl7t4AHiWdz99nNTPsI7HO5cO/4k7FuWzclae/O76Vb8p971red8Ayltp0uQTxFxfSyyt"
    "0Ob7rbM7Fp4XRdGPgmKgCguep+faHuxvKp63EnXqHxBbBxBAIDhYatR51+euBmEuuot8+Df1Hfg/"
    "MpK24MyOhXd5ufz8dGCfqaX5XC6mTZr0btpwR2sYhhx1RQIAx/zxgnr3Iorw+QQkLrPGBQImgDFA"
    "sT3t+dN/9DsgJNCBi3o93Bt4/vlmOvroqTXd+PPNW6gVcNEI3ITK2y3wV5s0+SSIciXha6WtpbRK"
    "+NcybX9qe3hv0xPnraI67w6JrQOVaBMxNM6rc6m7EoQFkIPTRi8X0w5aT2HsXwUqixwE3apQaLcz"
    "OxZ+xcvlPpUODIyItjRNNv9gwx3nVtPWtKWlAexvIZ9PkGraFCBE/cakU/uaN//+YLS91AVQNEKv"
    "aTSnczmTaqbbbWo+BiJ/RLR5flspk24u07atrXdP0xPTV6FO3YFq2hwMN+oGvcNdBcLnDkYbvdQF"
    "z1nQebLyvFNMklgRHnPiiJxo5Ss7kPx+473rtpSvoxLb5i76R8/PffIQYlvPpg13tB2MtgNimyII"
    "Ya9N3dQXpz7yB5TlfAnRKAxDeuw55AV9j3v5/InWGBAdjteMASaGMWk/a3Xaxi+tejIMu6iUyWV2"
    "x5K/EnY/Fee8WpOYiDjt+eysaXvo7i/2BEFGG9p6zZTi+Yu50V8rfYmtLA8FhiZ6WvqStdumPrIE"
    "EijQYH3JB2uYWOpbpPO5E+N9/YlJE5cmY3+YJHFJPJBoz6u3SXojQFIsFqlctz24Yc1WiHR7uUOo"
    "20SuH1q3CdV/RfrSZ8lX1XaUkj1GwPTppidmHgsUXLW7q6or/6cA+eCp05oc3DectTlAFBExHb7B"
    "zlrHSr3jlLPe++B377/3mbILWywWcfKZ7/kVxH5WsodNNQRIttY47fknvm3au3vuWbXiyaAYqGJT"
    "E+87618G6j93Emi8noF9Nut3EAgCS41encSx7T/6d4+gJ2BERdmPtKBYJESRi226XPu5ozL7hw53"
    "9iSBgJUisekt5Q9LWw/4BxvWPu7Efcvzcyw10wYhJrhqd7dEm9PqXtmZPks5xdnmp/IqwQgxzzv6"
    "N+ceA2TeXEW0UrB1F3Z0ns5adYzI/hm1tEkqTRKrPX/6rHmLZgzZq0GK/VusMYaotgdafnVIae/c"
    "SueqtCbd8bYf7oLIWtQrqohGIBixNMFrdAO8KHN3Ax4a04RgbmGlvVrtnzFJDCIQwY1BEKjm5mYp"
    "07Zx/aqfOWc2aj/HEDE1x7aMtmUH0Mb1d8vO9FnyWFWEQ5k2WlBFG/PgcqWzTWlvdprEll4lyvbb"
    "q5Em1vP9s/onHf+xKIpcSxjqSm9G+bc6a1yt3bRyn5SVumDOvM53V9P2wqnf3w3r1qFeUeUNGALB"
    "lmjbx0tBEPS0cGV6guyqwx/CXv4erTECkXB2R0d9K+BKbxrTg+tX/4+z9kGdy7NAan1pTFgpss5d"
    "V/mkEtsavix96bPwh8S23Ubg8YJJvzj3DWjttVwoFGz/5OMv83P5vzVJjfvLxrTYJbbGOJ3LnyjI"
    "L45KBmVpaUekvBuctZZqfNJE5T0gPHPW3M53FgoFG7QHDAT8wqnf3y0kK+kA2pxT43UDlzpX/P4r"
    "rpggDl1mZHsyxlw4k8QOzNfMmtv5hkKh3RaamyUIAn5o/erHrDHf80YQ24QgrDSL2EHaStmRXHqv"
    "7Eye3i+TErHblTrS9Jmmx6efwRzzDdrzTrDGCGptyx0G3Zxzoj1/gsCurnpZLdsSqf3IZPvXanR3"
    "SWW7KdXsWfMWn1NN27bTevc4Rzehroo2gGAF5KkcyN3JgFxqTSqlFC4i4kpPLpUhB17xEFM+Kra3"
    "iCsdUsuNiYgTwILIWmsSQhZ/y5k0DEPauH7Vz5y1X1Nai1RikEhmtVfuIREgGUqjEAmxEpAci8q+"
    "q8yxfQET75O+9FGq02qwl0AkqRMQ3ooj48g4Mo6MI+PIODKOjLEf/w+LY97m57aKqwAAAABJRU5E"
    "rkJggg=="
)


def _qgs_field(name, kind):
    """QgsField for QGIS 3 (QVariant) and later versions (QMetaType)."""
    try:
        from qgis.PyQt.QtCore import QVariant
        return QgsField(name, {"s": QVariant.String, "d": QVariant.Double}[kind])
    except (ImportError, AttributeError, TypeError):
        from qgis.PyQt.QtCore import QMetaType
        return QgsField(name, {"s": QMetaType.Type.QString, "d": QMetaType.Type.Double}[kind])


SETTINGS_SCOPE = "AS4RAW"     # project entries: the last settings of this tool


def _stored(key, default):
    """Last value used in this QGIS project, or the default."""
    value, ok = QgsProject.instance().readEntry(SETTINGS_SCOPE, key, "")
    return value if ok and value != "" else default


def qgis_help():
    """Help panel text of the tool (HTML)."""
    p = ["<p>Reads the file of a total station or GNSS receiver and creates the "
         "<b>ArchSurv point layer</b> (point_ID, x, y, z, code) for the AS4QGIS "
         "Synthesis models. The layer is editable; it is temporary unless you save it "
         "(for example as GeoPackage).</p>",
         "<p><b>Survey data file</b>: the format is recognised by itself.<br>"
         "<b>Code lines (word 41)</b>: Leica only - auto finds out whether a code line belongs "
         "to the next or the previous measurement.<br>"
         "<b>Restore ArchSurv IDs</b>: GSI drops leading zeros (37A03005 -> 0037A03005). "
         "Long IDs (feature 4-6, sequence number 3-6 digits) are kept as they are.<br>"
         "<b>Only ArchSurv IDs</b>: keeps stations and ArchSurv IDs such as 0000A00000 "
         "or 10462A02001.<br>"
         "<b>Coordinate reference system</b>: the system the instrument measured in "
         "(for example EPSG:31256).</p>"
         "<p>The tool remembers its last settings in the QGIS project.</p>",
         "<p>Lines that cannot be used are listed in the log with their line number and "
         "left out; the run does not stop because of them. If all coordinates look like "
         "longitude/latitude, the log warns: reproject the layer, the tool does not "
         "transform.</p>",
         "<h3>Formats</h3>"]
    for f in FORMAT_GUIDE:
        p.append("<p><b>%s</b> (%s)<br>%s<br><i>%s</i></p><pre style='font-size:small'>%s</pre>"
                 "<p>%s</p>" % (html.escape(f["name"]), f["ext"], html.escape(f["devices"]),
                                html.escape(f["export"]), html.escape("\n".join(f["example"])),
                                html.escape(f["reads"])))
    return "".join(p)


class AS4RawImport(QgsProcessingAlgorithm):
    INPUT = "INPUT"
    FORMAT = "FORMAT"
    ORDER = "ORDER"
    CODEMODE = "CODEMODE"
    AS4PAD = "AS4PAD"
    STATIONS = "STATIONS"
    AS4ONLY = "AS4ONLY"
    CRS = "CRS"
    OUTPUT = "OUTPUT"

    ORDER_KEYS = ("PENZD", "PNEZD")
    CODEMODE_KEYS = ("auto",) + CODE_BLOCK_MODES

    def tr(self, string):
        return QCoreApplication.translate("AS4RawImport", string)

    def createInstance(self):
        return AS4RawImport()

    def icon(self):
        pix = QPixmap()
        pix.loadFromData(QByteArray.fromBase64(LOGO_ICON_PNG.encode("ascii")), "PNG")
        return QIcon(pix)

    def name(self):
        return "as4raw"

    def displayName(self):
        return self.tr("AS4RAW - survey data to ArchSurv points")

    def group(self):
        return self.tr("AS4QGIS")

    def groupId(self):
        return "as4qgis"

    def shortHelpString(self):
        return qgis_help()

    def initAlgorithm(self, config=None):
        num = lambda key: int(_stored(key, "0"))
        flag = lambda key, default: _stored(key, "1" if default else "0") == "1"
        self.addParameter(QgsProcessingParameterFile(
            self.INPUT, self.tr("Survey data file"), behavior=QgsProcessingParameterFile.File,
            fileFilter="Survey data (*.gsi *.GSI *.idx *.IDX *.sdr *.SDR *.raw *.RAW *.rw5 *.RW5 "
                       "*.csv *.CSV *.txt *.TXT *.asc *.ASC);;All files (*.*)",
            defaultValue=_stored(self.INPUT, None)))
        self.addParameter(QgsProcessingParameterEnum(
            self.FORMAT, self.tr("Input format"),
            options=[self.tr("auto - recognise")] + [FORMAT_NAMES[k] for k in FORMATS[1:]],
            defaultValue=num(self.FORMAT)))
        self.addParameter(QgsProcessingParameterEnum(
            self.ORDER, self.tr("Text files without header row"),
            options=[self.tr("point, east, north, height, code"),
                     self.tr("point, north, east, height, code")], defaultValue=num(self.ORDER)))
        self.addParameter(QgsProcessingParameterEnum(
            self.CODEMODE, self.tr("Code lines (word 41) belong to"),
            options=[self.tr("auto - find out from the file"), self.tr("the next measurement"),
                     self.tr("the previous measurement"), self.tr("all following measurements"),
                     self.tr("ignore code lines")], defaultValue=num(self.CODEMODE)))
        self.addParameter(QgsProcessingParameterBoolean(
            self.AS4PAD, self.tr("Restore ArchSurv IDs (37A03005 -> 0037A03005)"),
            defaultValue=flag(self.AS4PAD, True)))
        self.addParameter(QgsProcessingParameterBoolean(
            self.STATIONS, self.tr("Station points"), defaultValue=flag(self.STATIONS, True)))
        self.addParameter(QgsProcessingParameterBoolean(
            self.AS4ONLY, self.tr("Only ArchSurv IDs (0000A00000) and stations"),
            defaultValue=flag(self.AS4ONLY, False)))
        self.addParameter(QgsProcessingParameterCrs(
            self.CRS, self.tr("Coordinate reference system of the measurements"),
            defaultValue=_stored(self.CRS, "ProjectCrs")))
        point_type = getattr(QgsProcessing, "TypeVectorPoint", None)
        if point_type is None:
            point_type = QgsProcessing.SourceType.TypeVectorPoint
        self.addParameter(QgsProcessingParameterFeatureSink(
            self.OUTPUT, self.tr("ArchSurv points"), type=point_type))

    def processAlgorithm(self, parameters, context, feedback):
        src = self.parameterAsFile(parameters, self.INPUT, context)
        if not src or not os.path.isfile(src):
            raise QgsProcessingException(self.tr("File not found: %s") % src)
        enum = lambda key: self.parameterAsEnum(parameters, key, context)
        flag = lambda key: self.parameterAsBoolean(parameters, key, context)
        crs = self.parameterAsCrs(parameters, self.CRS, context)
        self._remember = {self.INPUT: src, self.CRS: crs.authid() if crs.isValid() else ""}
        for key in (self.FORMAT, self.ORDER, self.CODEMODE):
            self._remember[key] = str(enum(key))
        for key in (self.AS4PAD, self.STATIONS, self.AS4ONLY):
            self._remember[key] = "1" if flag(key) else "0"
        conv = read_any(src, fmt=FORMATS[enum(self.FORMAT)], order=self.ORDER_KEYS[enum(self.ORDER)],
                        code_blocks=self.CODEMODE_KEYS[enum(self.CODEMODE)], as4_pad=flag(self.AS4PAD),
                        stations=flag(self.STATIONS), as4_only=flag(self.AS4ONLY))
        for line in summary_text(conv, os.path.basename(src)).splitlines():
            feedback.pushInfo(line)

        fields = QgsFields()
        fields.append(_qgs_field("point_ID", "s"))
        for name in ("x", "y", "z"):
            fields.append(_qgs_field(name, "d"))
        fields.append(_qgs_field("code", "s"))
        wkb = getattr(QgsWkbTypes, "PointZ", None)
        if wkb is None:
            from qgis.core import Qgis
            wkb = Qgis.WkbType.PointZ
        sink, dest_id = self.parameterAsSink(parameters, self.OUTPUT, context, fields, wkb, crs)
        if sink is None:
            raise QgsProcessingException(self.invalidSinkError(parameters, self.OUTPUT))
        n = 0
        for pid, xs, ys, zs, code in conv.rows():
            x, y, z = float(xs), float(ys), float(zs)
            feat = QgsFeature(fields)
            feat.setGeometry(QgsGeometry(QgsPoint(x, y, z)))
            feat.setAttributes([pid, x, y, z, code])
            sink.addFeature(feat, QgsFeatureSink.FastInsert)
            n += 1
        if context.willLoadLayerOnCompletion(dest_id):
            context.layerToLoadOnCompletionDetails(dest_id).name = \
                os.path.splitext(os.path.basename(src))[0] + "_as4"
        feedback.pushInfo(self.tr("%d point(s) in the layer") % n)
        if n == 0:
            feedback.reportError(self.tr("No points with coordinates found - see the lines above."), False)
        return {self.OUTPUT: dest_id}

    def postProcessAlgorithm(self, context, feedback):
        # runs in the main thread: store the settings in the project
        for key, value in getattr(self, "_remember", {}).items():
            QgsProject.instance().writeEntry(SETTINGS_SCOPE, key, value)
        return {}
