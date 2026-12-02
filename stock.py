"""The stock list: the products of the videos in an Excel file that the seller keeps working in - one file for
every video unless the seller starts another (a list per month, per shop ...). A work goes into the list it was
saved into before, else into the one that was used last.

A row per product: date | name | details / flaws | price | status - "ยังไม่ขาย" until the seller sets "ขายแล้ว" in
Excel. The last column (hidden) says which work and product a row comes from, so saving a work again finds its own
rows instead of adding them twice - also after the seller has sorted the list.

The file belongs to the seller. The program only adds rows, and refreshes the name, details and price of a row
when they were changed HERE since it last wrote them. The status, whatever was typed into the file, its looks, any
further columns and sheets stay as they are; a row the seller deleted is not put back. Before every change the file
as it was is kept in cache/.
"""
import datetime
import os
import re
import shutil
import subprocess
import sys
import time

APP_DIR = os.path.dirname(os.path.abspath(__file__))
FILE_NAME = "รายการสินค้า.xlsx"
SHEET = "สินค้า"
HEADERS = ["วันที่", "ชื่อสินค้า", "รายละเอียด / ตำหนิ", "ราคา", "สถานะ", "รหัสอ้างอิง (โปรแกรมใช้ อย่าแก้)"]
DATE, NAME, DETAIL, PRICE, STATUS, KEY = range(6)
WIDTHS = [13, 34, 54, 13, 13, 46]
UNSOLD, SOLD = "ยังไม่ขาย", "ขายแล้ว"
BACKUP = os.path.join(APP_DIR, "cache", "stock-backup.xlsx")
ROOM = 5000  # rows the status list and the colour of sold rows are prepared for
NEW = "+new"  # stands for "a new file" where a list is chosen


class BadName(Exception):
    """A name for a new list that cannot be used: "empty", "chars", "long", or "taken" (a workbook of that name is
    there and is not one of our lists)."""


class Foreign(Exception):
    """A workbook that is not one of our lists. It is never written to."""


class Locked(Exception):
    """The file cannot be written - it is open in Excel. Nothing was changed."""


class Broken(Exception):
    """The file is there but cannot be read as a workbook. It is left alone."""


class NoExcel(Exception):
    """The package that reads and writes Excel files (openpyxl) is not installed."""


def _openpyxl():
    try:
        import openpyxl
    except ImportError:
        raise NoExcel("openpyxl")
    return openpyxl


def install():
    """Fetch openpyxl (a small download). Returns True when it can be used afterwards."""
    try:
        subprocess.run([sys.executable, "-m", "pip", "install", "openpyxl>=3.1"], capture_output=True, timeout=300)
        import importlib

        importlib.invalidate_caches()
        import openpyxl  # noqa: F401
    except Exception:
        return False
    return True


def path(cfg=None):
    """Where the stock list is: outputs/รายการสินค้า.xlsx, or what "stock_file" in settings.json says (a folder,
    e.g. one that Google Drive keeps in sync, or a full .xlsx path)."""
    custom = str((cfg or {}).get("stock_file") or "").strip()
    if custom:
        custom = os.path.expandvars(os.path.expanduser(custom))
        return custom if custom.lower().endswith(".xlsx") else os.path.join(custom, FILE_NAME)
    import project

    return os.path.join(project.OUT_ROOT, FILE_NAME)


def home(cfg=None):
    """The folder the lists are kept in: outputs/, or where "stock_file" points."""
    return os.path.dirname(path(cfg)) or "."


def _key(p):
    """What a list is known by: its file name (the folder may move, e.g. into Google Drive)."""
    return os.path.normcase(os.path.basename(str(p or "")))


def label(p):
    """A list as the seller knows it: the file name without .xlsx."""
    name = os.path.basename(str(p))
    return name[:-5] if name.lower().endswith(".xlsx") else name


_SEEN = {}  # (file, when it changed, its size) -> whether that workbook is one of our lists


def is_list(p):
    """True for a workbook with our list in it, False for any other, None when it cannot be looked into right now.
    Read from the outside of the file (the names of its sheets, its texts), without loading it."""
    import zipfile

    try:
        st = os.stat(p)
    except OSError:
        return None
    mark = (os.path.normcase(os.path.abspath(p)), st.st_mtime_ns, st.st_size)
    if mark in _SEEN:
        return _SEEN[mark]
    try:
        with zipfile.ZipFile(p) as z:
            ours = f'name="{SHEET}"' in z.read("xl/workbook.xml").decode("utf-8", "replace")
            if not ours:  # the sheet was renamed: our heading of the reference column still tells
                names, texts = z.namelist(), "xl/sharedStrings.xml"
                if texts in names and z.getinfo(texts).file_size < 8_000_000:  # where Excel keeps every text
                    ours = HEADERS[KEY] in z.read(texts).decode("utf-8", "replace")
                for n in names:  # a file only this program wrote has them in the sheet, the headings at its start
                    if not ours and n.startswith("xl/worksheets/") and n.endswith(".xml"):
                        with z.open(n) as f:
                            ours = HEADERS[KEY] in f.read(200_000).decode("utf-8", "replace")
    except (zipfile.BadZipFile, KeyError):
        ours = False
    except OSError:
        return None
    if len(_SEEN) > 200:
        _SEEN.clear()
    _SEEN[mark] = ours
    return ours


def lists(cfg=None, known=()):
    """The lists there are to choose from, the one written last first: [full path]. A workbook in the folder is one
    only when our list is in it - the program never offers to write into the seller's other Excel files. The
    standard list is always among them, also before it exists (the first save makes it). `known`: names of lists
    that stay on offer while they cannot be looked into (busy for a moment)."""
    folder, std = home(cfg), path(cfg)
    known = {_key(k) for k in known if k}
    found = {}
    try:
        names = os.listdir(folder)
    except OSError:
        names = []
    for n in names:
        p = os.path.join(folder, n)
        if n.startswith("~") or not n.lower().endswith(".xlsx") or not os.path.isfile(p):
            continue
        ours = is_list(p)
        if ours or _key(p) == _key(std) or (ours is None and _key(p) in known):
            found[_key(p)] = p

    def changed(p):
        try:
            return os.path.getmtime(p)
        except OSError:
            return 0

    out = sorted(found.values(), key=changed, reverse=True)
    return out if _key(std) in found else out + [std]


_BAD = re.compile(r'[\\/:*?"<>|\x00-\x1f]')
_RESERVED = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}


def new_path(cfg, name):
    """The full path of a list of this name in the folder of the lists (it may be there already: then it is that
    list). Raises BadName."""
    n = str(name or "").strip()
    if n.lower().endswith(".xlsx"):
        n = n[:-5]
    n = n.strip().rstrip(". ")
    if not n:
        raise BadName("empty")
    if _BAD.search(n) or n.startswith("~") or n.lower() in _RESERVED:
        raise BadName("chars")
    if len(n) > 80:
        raise BadName("long")
    p = os.path.join(home(cfg), n + ".xlsx")
    if os.path.isfile(p) and _key(p) != _key(path(cfg)) and is_list(p) is False:
        raise BadName("taken")
    return p


def records(proj):
    """What this work has written into which list: {file name: {"at", "file", "rows"}}. A work that was saved by
    v1.23 knows of one list only."""
    st = (proj or {}).get("stock") or {}
    if isinstance(st.get("files"), dict):
        return st["files"]
    if st.get("file") and "rows" in st:
        return {_key(st["file"]): {"at": st.get("at"), "file": st["file"], "rows": st.get("rows") or {}}}
    return {}


def record(proj, target):
    """What this work has written into one list ({} = nothing yet)."""
    return records(proj).get(_key(target)) or {}


def pick(proj, cfg=None, files=None):
    """The list a work goes into unless the seller chooses another: the one it was saved into last, else the one
    that was used last (by any work), else the standard one."""
    files = lists(cfg) if files is None else files
    by = {_key(p): p for p in files}
    recs = records(proj)
    for k in sorted(recs, key=lambda k: recs[k].get("at") or 0, reverse=True):
        if k in by and os.path.isfile(by[k]):
            return by[k]
    last = _key((cfg or {}).get("stock_last"))
    if last and last in by and os.path.isfile(by[last]):
        return by[last]
    return path(cfg)


def backup_of(target, cfg=None):
    """Where a list as it was before the last change is kept: cache/stock-backup.xlsx for the standard list,
    cache/stock-backup-<name>.xlsx for any other."""
    if _key(target) == _key(path(cfg)):
        return BACKUP
    return os.path.join(os.path.dirname(BACKUP), f"stock-backup-{label(target)}.xlsx")


_STAMP = re.compile(r"(?<!\d)(20\d{2})[-_.]?(\d{2})[-_.]?(\d{2})(?:[-_ T.]?\d{6}\d*)?(?!\d)")


def video_date(proj):
    """The day the video was shot when its file name says so (phones write 20261202_180133.mp4), else the day
    it was analysed."""
    made = datetime.date.fromtimestamp(proj.get("created") or time.time())
    m = _STAMP.search(str(proj.get("src_name") or ""))
    if m:
        try:
            day = datetime.date(*(int(x) for x in m.groups()))
            if day <= made + datetime.timedelta(days=2):  # a number that only looks like a date lies in the future
                return day
        except ValueError:
            pass
    return made


_ONE_AMOUNT = re.compile(r"^(?:ราคา|฿)?\s*(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?\s*(?:บาท|฿|baht|thb)?\.?$", re.I)


def price_value(text):
    """A price that is one plain amount ("5,000 บาท") as a number, so Excel can sort and add it up; anything
    else ("2 ชิ้น 300 บาท", nothing) as the text it is."""
    t = str(text or "").strip()
    m = _ONE_AMOUNT.match(t)
    if not m:
        return t
    v = float(m.group(1).replace(",", "") + (m.group(2) or ""))
    return int(v) if v == int(v) else v


def detail(p):
    """What goes into the details column: the selling point, then the flaws that were mentioned."""
    note, flaws = (str(p.get(k) or "").strip() for k in ("note", "flaws"))
    if flaws and not flaws.startswith("ตำหนิ"):
        flaws = "ตำหนิ: " + flaws
    return " · ".join(x for x in (note, flaws) if x)


def rows_of(proj):
    """The products of a work as rows for the list."""
    import project

    day = video_date(proj)
    return [{"pid": str(p["pid"]), "key": f"{proj['name']}#{p['pid']}", "date": day,
             "name": str(p.get("name") or "").strip(), "detail": detail(p), "price": str(p.get("price") or "").strip()}
            for p in project.ensure_pids(proj)]


def _written(r):
    return [r["name"], r["detail"], r["price"]]


def pending(proj, target=None):
    """(written as they are now, new or changed since they were written) - counts of this work's products, for one
    list (the one that was written last when none is named)."""
    last = (record(proj, target) if target else proj.get("stock") or {}).get("rows") or {}
    rows = rows_of(proj)
    same = sum(1 for r in rows if last.get(r["pid"]) == _written(r))
    return same, len(rows) - same


def _video(name):
    """The video a work was made from: the name of the work without the time it was analysed."""
    return re.sub(r"_\d{8}-\d{6}$", "", str(name))


def _flat(text):
    return "".join(str(text or "").lower().split())


def _day(value):
    """The date in a cell as a date (a date comes back from the file with a time of day)."""
    return value.date() if isinstance(value, datetime.datetime) else value


def _format(ws):
    """A new list: headings, widths, the choice of status, sold rows in green."""
    from openpyxl.formatting.rule import FormulaRule
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    from openpyxl.worksheet.datavalidation import DataValidation

    ws.title = SHEET
    for i, title in enumerate(HEADERS, 1):
        c = ws.cell(1, i, title)
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill(start_color="1F4E78", end_color="1F4E78", fill_type="solid")
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        ws.column_dimensions[get_column_letter(i)].width = WIDTHS[i - 1]
    ws.row_dimensions[1].height = 24
    ws.column_dimensions[get_column_letter(KEY + 1)].hidden = True
    ws.freeze_panes = "A2"
    status = get_column_letter(STATUS + 1)
    # a list to pick from, not a rule: the seller may type a word of their own ("จอง")
    dv = DataValidation(type="list", formula1=f'"{UNSOLD},{SOLD}"', allow_blank=True, showErrorMessage=False)
    dv.add(f"{status}2:{status}{ROOM}")
    ws.add_data_validation(dv)
    ws.conditional_formatting.add(
        f"A2:{status}{ROOM}",
        FormulaRule(formula=[f'${status}2="{SOLD}"'], font=Font(color="6B6B6B"),
                    fill=PatternFill(start_color="E2EFDA", end_color="E2EFDA", fill_type="solid")))


def _sheet(wb):
    """The sheet with the list in a workbook that exists: the one with our reference column, else the one of our
    name, else a new one (the seller's other sheets are never written to)."""
    for ws in wb.worksheets:
        if any(ws.cell(1, i).value == HEADERS[KEY] for i in range(1, min(ws.max_column, 40) + 1)):
            return ws
    if SHEET in wb.sheetnames:
        return wb[SHEET]
    ws = wb.create_sheet(SHEET)
    _format(ws)
    return ws


def _columns(ws):
    """(column number of each of our headings, the last column that has a heading). A heading that is gone
    (renamed, deleted) gets a new column at the end: nothing is ever written under a heading that is not ours."""
    found = {}
    last = 0
    for i in range(1, min(ws.max_column, 60) + 1):
        v = ws.cell(1, i).value
        if v not in (None, ""):
            last = i
            if v in HEADERS and v not in found:
                found[v] = i
    cols = []
    for title in HEADERS:
        if title not in found:
            last += 1
            ws.cell(1, last, title)
            found[title] = last
        cols.append(found[title])
    return cols, last


def save(proj, cfg=None, now=None, target=None):
    """Put the products of this work into a stock list: `target`, else the standard one.

    Returns {"path", "added", "updated", "same", "gone", "other"}: rows written new, rows refreshed, rows that
    were there already, rows the seller has deleted (they stay out), and rows that an earlier analysis of the same
    video put there under another name (possible doubles - only the seller can tell).
    The work remembers what it wrote into which list (proj["stock"]); the caller saves the work.
    Raises Locked (file open in Excel), Broken (not a workbook), Foreign (a workbook that is not a list of ours),
    NoExcel (openpyxl missing).

    The same video analysed once more is a new work with the same products: a product whose row is there from
    the earlier work (same video, same day, same name) takes that row over instead of getting a second one.
    """
    xl = _openpyxl()
    from openpyxl.styles import Alignment
    from openpyxl.utils import get_column_letter

    target = target or path(cfg)
    os.makedirs(os.path.dirname(target) or ".", exist_ok=True)
    exists = os.path.isfile(target)
    if exists:
        if _key(target) != _key(path(cfg)) and is_list(target) is False:
            raise Foreign(target)
        try:
            wb = xl.load_workbook(target)
        except PermissionError as e:
            raise Locked(str(e))
        except Exception as e:
            raise Broken(f"{type(e).__name__}: {e}")
        ws = _sheet(wb)
    else:
        wb = xl.Workbook()
        ws = wb.active
        _format(ws)
    cols, last_col = _columns(ws)
    col = cols.__getitem__

    last_row, where = 1, {}  # the last row with anything in it; the row of every reference
    for (r, c), cell in list(ws._cells.items()):  # only the cells that exist: no row counts for its looks alone
        if r > 1 and cell.value not in (None, ""):
            last_row = max(last_row, r)
            if c == col(KEY):
                where[str(cell.value)] = min(r, where.get(str(cell.value), r))

    def put(row, field, r):
        """Write the name, the details or the price of a product into its row."""
        if field == PRICE:
            value = price_value(r["price"])
            c = ws.cell(row, col(PRICE), None if value == "" else value)
            c.alignment = Alignment(horizontal="right", vertical="top")
            if not isinstance(value, str):
                c.number_format = "#,##0.##" if isinstance(value, float) else "#,##0"
        else:
            text = r["name"] if field == NAME else r["detail"]
            ws.cell(row, col(field), text or None).alignment = Alignment(vertical="top", wrap_text=True)

    rows = rows_of(proj)
    day = video_date(proj)
    present = any(k.rsplit("#", 1)[0] == proj["name"] for k in where)  # rows of this work are in the file
    twins = {}  # rows of this video from an earlier analysis of it, by product name
    for key, row in sorted(where.items(), key=lambda kv: kv[1]):
        earlier = key.rsplit("#", 1)[0]
        if (earlier != proj["name"] and _video(earlier) == _video(proj["name"])
                and _day(ws.cell(row, col(DATE)).value) == day):
            twins.setdefault(_flat(ws.cell(row, col(NAME)).value), []).append(row)
    before = record(proj, target).get("rows") or {}  # what this work wrote into THIS list
    added = updated = same = taken = gone = 0
    for r in rows:
        row, new, old = where.get(r["key"]), _written(r), before.get(r["pid"])
        if row is None and old is not None and present:
            gone += 1  # written before and no longer there: the seller deleted the row, it is not put back
        elif row is None and twins.get(_flat(r["name"])):
            row = twins[_flat(r["name"])].pop(0)  # its row from the earlier analysis: this product's from now on
            ws.cell(row, col(KEY), r["key"])
            for field in (DETAIL, PRICE):  # gaps are filled; what stands there stays - the seller may have typed it
                if new[field - NAME] and ws.cell(row, col(field)).value in (None, ""):
                    put(row, field, r)
            taken += 1
            same += 1
        elif row is None:
            last_row += 1
            c = ws.cell(last_row, col(DATE), r["date"])
            c.number_format = "DD/MM/YYYY"
            c.alignment = Alignment(horizontal="center", vertical="top")
            ws.cell(last_row, col(STATUS), UNSOLD).alignment = Alignment(horizontal="center", vertical="top")
            ws.cell(last_row, col(KEY), r["key"])
            for field in (NAME, DETAIL, PRICE):
                put(last_row, field, r)
            added += 1
        elif old is None or old == new:
            same += 1  # not changed here since it was written: the file has the say
        else:
            for field in (NAME, DETAIL, PRICE):
                if new[field - NAME] != old[field - NAME]:
                    put(row, field, r)
            updated += 1

    if added or updated or taken or not exists:
        # sorting and filtering in Excel move whole rows only inside this range: the reference must be in it
        ws.auto_filter.ref = f"A1:{get_column_letter(max(last_col, max(cols)))}{max(last_row, 2)}"
        tmp = os.path.join(os.path.dirname(target) or ".", f"~autoclip-{os.getpid()}.xlsx")
        try:
            wb.save(tmp)
            if exists:
                keep = backup_of(target, cfg)
                os.makedirs(os.path.dirname(keep), exist_ok=True)
                shutil.copy2(target, keep)
            os.replace(tmp, target)
        except PermissionError as e:
            raise Locked(str(e))
        finally:
            try:
                if os.path.exists(tmp):
                    os.remove(tmp)
            except OSError:
                pass
    at, written = now or time.time(), {r["pid"]: _written(r) for r in rows}
    recs = dict(records(proj))
    recs[_key(target)] = {"at": at, "file": target, "rows": written}
    proj["stock"] = {"at": at, "file": target, "rows": written, "files": recs}  # the first three: the last save
    return {"path": target, "added": added, "updated": updated, "same": same, "gone": gone,
            "other": sum(len(v) for v in twins.values())}
