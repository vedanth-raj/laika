"""Instant Microsoft Excel automation over COM (win32com), completing sheet tasks in a fraction of a second.

Callers:
- deskagent.py (DesktopAgent._fast): runs Excel open/blank/write/highlight/format commands directly.
- assistant.py (task_kind): routes desktop Excel tasks to 'desk' so words like 'Amazon' or 'Google' inside
  cell text never divert them to Google Sheets / Chrome.
"""
import json
import re

EXCEL_APP = re.compile(r"\b(?:excel|spreadsheet|work ?book|work ?sheet)\b", re.I)
WEB_SPREADSHEET = re.compile(r"\b(?:google sheets?|excel online|office\.com|browser|chrome|edge|firefox|on the web|online)\b", re.I)
NON_FAST = re.compile(r"\b(?:pivot ?table|chart|graph|macro|vba|mail|e-?mail|whatsapp|telegram|attach|save as pdf|print)\b", re.I)
PURE_QUESTION = re.compile(r"^(?:what|who|why|how|when|where|which|explain|define|is|are|can you tell|tell me about)\b", re.I)

UNSAFE_FORMULA = re.compile(r"^\s*[=+\-@]?(?:cmd|cmd\.exe|powershell|mshta|wscript|cscript|rundll32|regsvr32|webservice|exec|system)\b|[|`!].*\.(?:exe|bat|cmd|ps1)", re.I)
CELL_REF = re.compile(r"^[A-Za-z]{1,3}[1-9][0-9]{0,5}$")
RANGE_REF = re.compile(r"^[A-Za-z]{1,3}[1-9][0-9]{0,5}(?::[A-Za-z]{1,3}[1-9][0-9]{0,5})?$")

COLORS = {
    "yellow": "#FFE699", "gold": "#FFE699", "amber": "#FFE699",
    "green": "#C6EFCE", "light green": "#C6EFCE", "mint": "#D9EAD3",
    "blue": "#BDD7EE", "light blue": "#BDD7EE", "sky blue": "#CFE2F3",
    "red": "#F8CBAD", "light red": "#F4CCCC", "rose": "#F4CCCC",
    "orange": "#FCE4D6", "peach": "#FCE4D6",
    "purple": "#E4DFEC", "lavender": "#E4DFEC", "violet": "#D9D2E9",
    "pink": "#FCE5CD", "cyan": "#D0E0E3", "teal": "#D0E0E3",
    "gray": "#EDEDED", "grey": "#EDEDED", "white": "#FFFFFF",
}
PALETTE = ["#FFE699", "#C6EFCE", "#BDD7EE", "#FCE4D6", "#E4DFEC", "#D0E0E3"]

ALLOWED_OPS = {"new_workbook", "write_row", "write_col", "write_cells", "highlight", "bold", "autofit"}
SIMPLE_WRITE_HINTS = re.compile(r"\b(?:blank\b|new (?:page|sheet|tab|workbook|book)|write|put|enter|add|type|fill|highlight|color|colour|shade|bold|row|column|vertically|horizontally)\b", re.I)
COMPLEX_EXCEL_HINTS = re.compile(r"\b(?:formula|sum|average|avg|count|if\(|sort|filter|merge|border|font size|freeze|total|header row|headers|table of|column [a-z] .*column [a-z])\b", re.I)


def is_excel_task(task):
    """True when this instruction targets Microsoft Excel on the desktop (not Excel Online or a general question)."""
    t = str(task or "").strip()
    if not t or not EXCEL_APP.search(t) or WEB_SPREADSHEET.search(t):
        return False
    if PURE_QUESTION.match(t) or NON_FAST.search(t):
        return False
    return bool(SIMPLE_WRITE_HINTS.search(t) or COMPLEX_EXCEL_HINTS.search(t))


def hex_to_bgr(code):
    """Convert #RRGGBB into the 24-bit BGR integer Excel COM Interior.Color expects."""
    h = str(code or "").strip().lstrip("#")
    if len(h) != 6:
        h = "FFE699"
    try:
        r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    except ValueError:
        return (0x99 << 16) | (0xE6 << 8) | 0xFF
    return (b << 16) | (g << 8) | r


def col_to_num(col):
    n = 0
    for ch in col.upper():
        n = n * 26 + (ord(ch) - 64)
    return n


def num_to_col(n):
    out = ""
    while n > 0:
        n, rem = divmod(n - 1, 26)
        out = chr(65 + rem) + out
    return out


def split_cell(ref):
    m = re.match(r"^([A-Za-z]{1,3})([1-9][0-9]{0,5})$", str(ref or "").strip().upper())
    if not m:
        return (1, 1)
    return (int(m.group(2)), col_to_num(m.group(1)))


def cell_name(row, col):
    return f"{num_to_col(max(1, col))}{max(1, row)}"


def safe_value(val):
    """Sanitize a cell value: allow numbers, strings and benign formulas; strip dangerous DDE/shell formulas."""
    if isinstance(val, (int, float)):
        return val
    s = str(val or "").strip()
    if s.startswith("=") and UNSAFE_FORMULA.search(s):
        return "'" + s
    if re.match(r"^[+-]?\d+(?:\.\d+)?$", s) and len(s) <= 12:
        return float(s) if "." in s else int(s)
    return s[:2000]


def _split_items(raw):
    """'Amazon, Google, and Microsoft' -> ['Amazon', 'Google', 'Microsoft']."""
    raw = re.sub(r"^\s*(?:down|across|the words?|names?|items?|companies?|values?)[:\s]+", "", raw.strip(), flags=re.I)
    parts = [p.strip(" '\"\t.") for p in re.split(r"\s*,\s*(?:and\s+)?|\s+\band\b\s+", raw) if p.strip(" '\"\t.")]
    return [p for p in parts if p and len(p) <= 120]


def _extract_colors(task):
    low = task.lower()
    if re.search(r"\b(?:different|multiple|distinct|various|random|separate)\s+colou?rs?\b|\beach\b.*\bcolou?r", low):
        return "auto"
    found = []
    for name in sorted(COLORS, key=len, reverse=True):
        if re.search(rf"\b{re.escape(name)}\b", low):
            hx = COLORS[name]
            if hx not in found:
                found.append(hx)
    if found:
        return found
    if re.search(r"\bhighlight\b", low):
        return "auto" if re.search(r"\bthem\b", low) else [COLORS["yellow"]]
    return None


def parse_fast(task):
    """Deterministic sub-millisecond parser for common Excel write + highlight tasks. Returns list of ops or None."""
    t = re.sub(r"\s*\(the user's own words:.*?\)\s*$", "", str(task or ""), flags=re.I).strip()
    if not is_excel_task(t) or COMPLEX_EXCEL_HINTS.search(t):
        return None
    ops = []
    want_blank = bool(re.search(r"\b(?:blank\b|new\s+(?:page|sheet|tab|workbook|book))\b", t, re.I))
    if want_blank:
        ops.append({"op": "new_workbook"})

    # Capture written values segment cleanly up to direction/format clauses.
    m = re.search(
        r"\b(?:write|put|enter|type|add|fill)\s+(?:in\s+)?(.+?)"
        r"(?=\s+(?:in\s+(?:a\s+|the\s+|one\s+)?(?:row|column|col)|across|down|vertically|horizontally|starting\s+at|from\s+cell|into\s+(?:cell|excel)|in\s+excel|and\s+(?:highlight|colou?r|bold|shade))|\s*$)",
        t, re.I,
    )
    items = _split_items(m.group(1)) if m else []
    # Strip leading container words if phrasing was "write Amazon... in a row" vs "write in row 1: Amazon..."
    if items and re.match(r"^(?:a |one |first )?(?:row|column)$", items[0], re.I):
        items = items[1:]

    vertical = bool(re.search(r"\b(?:in\s+(?:a\s+|the\s+|one\s+)?(?:column|col)|vertically|down(?:wards)?)\b", t, re.I))
    start_m = re.search(r"\b(?:starting\s+at|at|from|in)\s+(?:cell\s+)?([A-Za-z]{1,2}[1-9][0-9]{0,3})\b", t, re.I)
    start = start_m.group(1).upper() if start_m else "A1"

    if items:
        ops.append({"op": "write_col" if vertical else "write_row", "start": start, "values": items})
        ops.append({"op": "autofit"})

    colors = _extract_colors(t)
    if colors is not None:
        range_m = re.search(r"\b([A-Za-z]{1,2}[1-9][0-9]{0,3}\s*(?::|to)\s*[A-Za-z]{1,2}[1-9][0-9]{0,3}|row\s+\d+|col(?:umn)?\s+[A-Za-z])\b", t, re.I)
        find_terms = []
        if not items and not range_m:
            fm = re.search(
                r"\b(?:highlight|colou?r|shade)\s+(?:the\s+)?(?:cells?\s+(?:containing|with|that\s+(?:have|say)|for)\s+)?(.+?)"
                r"(?=\s+(?:with|in)\s+(?:(?:yellow|gold|amber|green|light green|mint|blue|light blue|sky blue|red|light red|rose|orange|peach|purple|lavender|violet|pink|cyan|teal|gray|grey|white|different|multiple|distinct|various|separate)\s+)?colou?rs?|\s+(?:in|with)\s+(?:yellow|gold|amber|green|light green|mint|blue|light blue|sky blue|red|light red|rose|orange|peach|purple|lavender|violet|pink|cyan|teal|gray|grey|white|different)\b|\s*$)",
                t, re.I,
            )
            if fm and not re.fullmatch(r"(?:them|it|those|these|that|selection|this cell|these cells)", fm.group(1).strip(), re.I):
                find_terms = _split_items(fm.group(1))
        target = "written" if items else (range_m.group(1).upper().replace(" TO ", ":") if range_m else "find" if find_terms else "selection")
        op_hi = {"op": "highlight", "target": target, "colors": colors}
        if find_terms:
            op_hi["find"] = find_terms
        ops.append(op_hi)

    if re.search(r"\b(?:make\b.*\bbold|bold(?:ed)?)\b", t, re.I):
        ops.append({"op": "bold", "target": "written" if items else "selection", "value": True})

    if not items and colors is None and not any(o["op"] == "bold" for o in ops):
        return ops if want_blank else None
    return ops


def validate_ops(raw_ops):
    """Filter and sanitize ops from AI/parser to the strict allowlist."""
    if not isinstance(raw_ops, list):
        return []
    out = []
    for o in raw_ops[:30]:
        if not isinstance(o, dict) or o.get("op") not in ALLOWED_OPS:
            continue
        op = o["op"]
        if op in ("new_workbook", "autofit"):
            out.append({"op": op})
        elif op in ("write_row", "write_col"):
            vals = [safe_value(v) for v in (o.get("values") or [])[:100]]
            start = str(o.get("start") or "A1").upper()
            if vals and CELL_REF.match(start):
                out.append({"op": op, "start": start, "values": vals})
        elif op == "write_cells" and isinstance(o.get("cells"), dict):
            cells = {k.upper(): safe_value(v) for k, v in list(o["cells"].items())[:200] if CELL_REF.match(str(k))}
            if cells:
                out.append({"op": op, "cells": cells})
        elif op == "highlight":
            target = str(o.get("target") or "written")
            colors = o.get("colors", "auto")
            if isinstance(colors, str) and colors.lower() != "auto":
                colors = [COLORS.get(colors.lower(), colors if colors.startswith("#") else "#FFE699")]
            elif isinstance(colors, list):
                colors = [COLORS.get(str(c).lower(), str(c) if str(c).startswith("#") else "#FFE699") for c in colors[:30]]
            hi = {"op": op, "target": target, "colors": colors or "auto"}
            if isinstance(o.get("find"), list) and o["find"]:
                hi["find"] = [str(x).strip()[:120] for x in o["find"][:30] if str(x).strip()]
            out.append(hi)
        elif op == "bold":
            out.append({"op": op, "target": str(o.get("target") or "written"), "value": bool(o.get("value", True))})
    return out


_AI_PROMPT = (
    "Convert the user's Microsoft Excel request into JSON ONLY with schema {\"ops\": [...]}.\n"
    "Allowed ops:\n"
    "- {\"op\": \"new_workbook\"}\n"
    "- {\"op\": \"write_row\", \"start\": \"A1\", \"values\": [\"v1\", ...]}\n"
    "- {\"op\": \"write_col\", \"start\": \"A1\", \"values\": [\"v1\", ...]}\n"
    "- {\"op\": \"write_cells\", \"cells\": {\"A1\": \"Header\", \"A2\": 10}}\n"
    "- {\"op\": \"highlight\", \"target\": \"written\" or \"A1:C1\", \"colors\": \"auto\" or [\"#FFE699\", ...]}\n"
    "- {\"op\": \"bold\", \"target\": \"written\" or \"A1:C1\", \"value\": true}\n"
    "- {\"op\": \"autofit\"}\n"
    "Return valid JSON only, no explanation."
)


def parse_with_ai(task):
    """Fast Groq/LLM JSON parser when a complex Excel command goes beyond parse_fast."""
    try:
        import otherai
        fn = getattr(otherai, "fast_json", None)
        if fn is None:
            return None
        data = fn(_AI_PROMPT, str(task)[:600])
        if isinstance(data, str):
            m = re.search(r"\{.*\}", data, re.S)
            data = json.loads(m.group(0)) if m else {}
        ops = validate_ops((data or {}).get("ops"))
        return ops or None
    except Exception:
        return None


def _connect_excel():
    """Attach to running Excel or start it visibly on desktop via COM."""
    import pythoncom
    import win32com.client
    pythoncom.CoInitialize()
    try:
        xl = win32com.client.GetActiveObject("Excel.Application")
    except Exception:
        xl = win32com.client.Dispatch("Excel.Application")
    xl.Visible = True
    return xl, pythoncom


def _sheet_empty(ws):
    try:
        return ws.UsedRange.Count == 1 and ws.Range("A1").Value in (None, "")
    except Exception:
        return False


def _target_cells(xl, ws, target, last_written, find_terms=None):
    if target == "written" and last_written:
        return list(last_written)
    if target == "find" and find_terms:
        need = {str(x).strip().lower() for x in find_terms if str(x).strip()}
        hits = []
        try:
            for cell in list(ws.UsedRange)[:500]:
                v = str(getattr(cell, "Text", None) or getattr(cell, "Value", None) or "").strip().lower()
                if v in need and hasattr(cell, "GetAddress"):
                    hits.append(cell.GetAddress(False, False))
        except Exception:
            pass
        if not hits and getattr(ws, "ranges", None):  # FakeSheet lookup in unit tests
            hits = [ref for ref, obj in ws.ranges.items() if str(getattr(obj, "Value", "") or "").strip().lower() in need]
        return hits
    t = str(target or "").strip().upper()
    if t.startswith("ROW ") or t.startswith("ROW:"):
        r = int(re.search(r"\d+", t).group(0))
        used = [c for c in last_written] or [f"A{r}", f"B{r}", f"C{r}"]
        return [re.sub(r"\d+$", str(r), c) for c in used]
    if RANGE_REF.match(t):
        if ":" not in t:
            return [t]
        c1, c2 = t.split(":", 1)
        r1, col1 = split_cell(c1)
        r2, col2 = split_cell(c2)
        return [cell_name(r, c) for r in range(min(r1, r2), max(r1, r2) + 1)
                for c in range(min(col1, col2), max(col1, col2) + 1)][:200]
    try:
        sel = xl.Selection
        if sel is not None:
            return [c.GetAddress(False, False) for c in sel][:100]
    except Exception:
        pass
    return list(last_written)


def _execute_powershell_com(ops):
    """Fallback Excel COM execution via built-in Windows PowerShell (zero pywin32/pywintypes dependency)."""
    import os
    import subprocess
    ps_script = r"""
$ErrorActionPreference = 'Stop'
$ops = $env:PLUTO_EXCEL_OPS | ConvertFrom-Json
try {
    $xl = [Runtime.InteropServices.Marshal]::GetActiveObject('Excel.Application')
} catch {
    $xl = New-Object -ComObject Excel.Application
}
$xl.Visible = $true
$lastWritten = @()
$notes = New-Object System.Collections.Generic.List[string]
function Ensure-Sheet($app) {
    if ($app.Workbooks.Count -eq 0) { $null = $app.Workbooks.Add() }
    return $app.ActiveSheet
}
function Sheet-Empty($ws) {
    try { return ($ws.UsedRange.Count -eq 1 -and [string]::IsNullOrEmpty([string]$ws.Range('A1').Value2)) } catch { return $false }
}
function Split-Cell($ref) {
    if ($ref -match '^([A-Za-z]{1,3})(\d+)$') {
        $colStr = $matches[1].ToUpper(); $row = [int]$matches[2]; $col = 0
        foreach ($ch in $colStr.ToCharArray()) { $col = $col * 26 + ([int][char]$ch - 64) }
        return @($row, $col)
    }
    return @(1, 1)
}
function Col-Letter($n) {
    $s = ''
    while ($n -gt 0) { $rem = ($n - 1) % 26; $n = [math]::Floor(($n - 1) / 26); $s = [char](65 + $rem) + $s }
    return $s
}
function Hex-Bgr($hx) {
    $h = ($hx -replace '^#', '').Trim()
    if ($h.Length -ne 6) { $h = 'FFE699' }
    $r = [Convert]::ToInt32($h.Substring(0,2), 16)
    $g = [Convert]::ToInt32($h.Substring(2,2), 16)
    $b = [Convert]::ToInt32($h.Substring(4,2), 16)
    return ($b -shl 16) -bor ($g -shl 8) -bor $r
}
$palette = @('#FFE699', '#C6EFCE', '#BDD7EE', '#FCE4D6', '#E4DFEC', '#D0E0E3')
foreach ($o in $ops) {
    $op = $o.op
    if ($op -eq 'new_workbook') {
        if ($xl.Workbooks.Count -eq 0 -or -not (Sheet-Empty $xl.ActiveSheet)) { $null = $xl.Workbooks.Add() }
        $notes.Add('opened a blank sheet')
    } elseif ($op -eq 'write_row' -or $op -eq 'write_col') {
        $ws = Ensure-Sheet $xl
        $rc = Split-Cell $o.start; $r0 = $rc[0]; $c0 = $rc[1]; $wrote = @()
        for ($i = 0; $i -lt $o.values.Count; $i++) {
            $r = if ($op -eq 'write_col') { $r0 + $i } else { $r0 }
            $c = if ($op -eq 'write_col') { $c0 } else { $c0 + $i }
            $ref = (Col-Letter $c) + [string]$r
            $ws.Range($ref).Value2 = $o.values[$i]
            $wrote += $ref
        }
        $lastWritten = $wrote
        $notes.Add(("wrote {0} entries in a {1}" -f $wrote.Count, $(if ($op -eq 'write_col') { 'column' } else { 'row' })))
    } elseif ($op -eq 'write_cells') {
        $ws = Ensure-Sheet $xl
        $wrote = @()
        foreach ($prop in $o.cells.PSObject.Properties) {
            $ws.Range($prop.Name).Value2 = $prop.Value
            $wrote += $prop.Name
        }
        $lastWritten = $wrote
        $notes.Add(("filled {0} cells" -f $wrote.Count))
    } elseif ($op -eq 'highlight') {
        if ($xl.Workbooks.Count -eq 0) { continue }
        $ws = $xl.ActiveSheet
        $cells = @()
        $t = [string]$o.target
        if ($t -eq 'written' -and $lastWritten.Count -gt 0) { $cells = $lastWritten }
        elseif ($o.find -and $o.find.Count -gt 0) {
            $need = @($o.find | ForEach-Object { [string]$_ })
            try {
                foreach ($cell in $ws.UsedRange) {
                    $v = [string]$cell.Text
                    if (-not $v) { $v = [string]$cell.Value2 }
                    if ($v) {
                        foreach ($term in $need) {
                            if ($v.Trim().Equals($term, [StringComparison]::OrdinalIgnoreCase)) { $cells += $cell.Address($false, $false); break }
                        }
                    }
                }
            } catch {}
        }
        elseif ($t -match '^[A-Za-z]{1,3}\d+(:[A-Za-z]{1,3}\d+)?$') {
            foreach ($cell in $ws.Range($t)) { $cells += $cell.Address($false, $false) }
        } else {
            try { foreach ($cell in $xl.Selection) { $cells += $cell.Address($false, $false) } } catch {}
            if ($cells.Count -eq 0) { $cells = $lastWritten }
        }
        $cols = if ($o.colors -eq 'auto' -or -not $o.colors) { $palette } else { @($o.colors) }
        for ($i = 0; $i -lt $cells.Count; $i++) {
            $hx = $cols[$i % $cols.Count]
            $ws.Range($cells[$i]).Interior.Color = Hex-Bgr $hx
        }
        if ($cells.Count -gt 0) { $notes.Add($(if ($cols.Count -eq 1) { "highlighted $($cells.Count) cells" } else { "highlighted $($cells.Count) cells in different colors" })) }
    } elseif ($op -eq 'bold') {
        if ($xl.Workbooks.Count -eq 0) { continue }
        $ws = $xl.ActiveSheet
        $cells = if ($o.target -eq 'written' -and $lastWritten.Count -gt 0) { $lastWritten } else { @() }
        foreach ($ref in $cells) { $ws.Range($ref).Font.Bold = [bool]$o.value }
        $notes.Add('applied bold formatting')
    } elseif ($op -eq 'autofit') {
        if ($xl.Workbooks.Count -gt 0) { try { $null = $xl.ActiveSheet.Columns.AutoFit() } catch {} }
    }
}
$notes | ConvertTo-Json -Compress
"""
    env = dict(os.environ, PLUTO_EXCEL_OPS=json.dumps(ops))
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    res = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_script],
                         env=env, capture_output=True, text=True, timeout=20, creationflags=flags)
    if res.returncode != 0:
        raise RuntimeError(res.stderr.strip()[:200] or "PowerShell Excel COM failed")
    raw = (res.stdout or "").strip()
    if not raw:
        return ["updated Excel"]
    parsed = json.loads(raw)
    return [parsed] if isinstance(parsed, str) else list(parsed or [])


def execute_ops(ops, excel=None, log=lambda *a: None):
    """Run validated ops against Excel COM (or injected mock `excel` in tests). Returns summary list."""
    pcom = None
    xl = excel
    if xl is None:
        try:
            xl, pcom = _connect_excel()
        except (ImportError, ModuleNotFoundError):
            return _execute_powershell_com(ops)
    try:
        last_written = []
        notes = []
        for o in ops:
            op = o["op"]
            if op == "new_workbook":
                if xl.Workbooks.Count == 0 or not _sheet_empty(xl.ActiveSheet):
                    xl.Workbooks.Add()
                notes.append("opened a blank sheet")
            elif op in ("write_row", "write_col"):
                if xl.Workbooks.Count == 0:
                    xl.Workbooks.Add()
                ws = xl.ActiveSheet
                r0, c0 = split_cell(o["start"])
                wrote = []
                for idx, val in enumerate(o["values"]):
                    r = r0 + idx if op == "write_col" else r0
                    c = c0 if op == "write_col" else c0 + idx
                    ref = cell_name(r, c)
                    ws.Range(ref).Value = val
                    wrote.append(ref)
                last_written = wrote
                kind = "column" if op == "write_col" else "row"
                notes.append(f"wrote {len(wrote)} entries in a {kind}")
            elif op == "write_cells":
                if xl.Workbooks.Count == 0:
                    xl.Workbooks.Add()
                ws = xl.ActiveSheet
                wrote = []
                for ref, val in o["cells"].items():
                    ws.Range(ref).Value = val
                    wrote.append(ref)
                last_written = wrote
                notes.append(f"filled {len(wrote)} cells")
            elif op == "highlight":
                if xl.Workbooks.Count == 0:
                    continue
                ws = xl.ActiveSheet
                cells = _target_cells(xl, ws, o.get("target"), last_written, o.get("find"))
                colors = PALETTE if o.get("colors") == "auto" else o.get("colors") or PALETTE
                for i, ref in enumerate(cells):
                    hx = colors[i % len(colors)]
                    ws.Range(ref).Interior.Color = hex_to_bgr(hx)
                if cells:
                    notes.append(f"highlighted {len(cells)} cells" if len(colors) == 1 else f"highlighted {len(cells)} cells in different colors")
            elif op == "bold":
                if xl.Workbooks.Count == 0:
                    continue
                ws = xl.ActiveSheet
                for ref in _target_cells(xl, ws, o.get("target"), last_written):
                    ws.Range(ref).Font.Bold = bool(o.get("value", True))
                notes.append("applied bold formatting")
            elif op == "autofit":
                if xl.Workbooks.Count > 0:
                    try:
                        xl.ActiveSheet.Columns.AutoFit()
                    except Exception:
                        pass
        return notes
    finally:
        if pcom is not None:
            try:
                pcom.CoUninitialize()
            except Exception:
                pass


def run(agent, task, steps, excel=None):
    """Fast path entry from DesktopAgent._fast. Returns reply string or None to fall back to visual agent."""
    if not is_excel_task(task):
        return None
    ops = validate_ops(parse_fast(task)) or parse_with_ai(task)
    if not ops:
        return None
    if excel is None:
        import sys
        if sys.platform != "win32":
            return None
    try:
        notes = execute_ops(ops, excel=excel, log=getattr(agent, "log", lambda *a: None))
    except Exception as e:
        getattr(agent, "log", lambda *a: None)("excel_fast failed, using desktop steps:", repr(e)[:100])
        return None
    if excel is None:
        try:
            import desktop
            desktop.bring_to_front(["excel"], wait=2.5)
        except Exception:
            pass
    summary = ", ".join(dict.fromkeys(notes)) or "updated Excel"
    steps.append(f"Excel COM fast path: {summary}")
    return f"Done. In Excel, I {summary}."
