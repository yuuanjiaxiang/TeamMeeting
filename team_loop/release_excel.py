"""Read the transfer plan and legacy detail workbooks using only the standard library."""
import io
import posixpath
import re
import zipfile
from xml.etree import ElementTree as ET

from .common import AppError

PLAN = "预计转测版本"
PLAN_FIELDS = "版本号 转测时间"
PAIRED_FIELDS = "主干分支版本号 主干转测时间 特性分支版本号 特性转测时间"
LEGACY_PLAN_FIELDS = "版本分支 预计转测版本 预计转测时间"
TICKETS = "工单关联"
TICKET_FIELDS = "特性版本号 SR编号 问题单号 主干版本号 SR描述 问题单标题"
DETAILS = {
    "整机主干": "主干编码 主干名称",
    "整机版本节点": "主干编码 节点编码 版本号 计划出包 实际出包 计划转测 实际转测 状态",
    "子系统特性及节点": "子系统 特性编号 特性名称 分支名 来源主干 来源节点 子系统节点 实际拉出",
    "合入与随包关系": "特性编号 子系统节点 目标主干 目标节点 计划合入 实际合入 计划带入 确认随包",
    "SR及关联": "来源 编号 描述 进展 特性编号 子系统节点 目标主干 目标节点 验证策略 验证状态 验证节点 交付状态 交付节点 证据链接",
    "问题单及关联": "来源 编号 标题 状态 特性编号 子系统节点 目标主干 目标节点",
}
TRUNKS, NODES, FEATURES, ROUTES, SRS, ISSUES = DETAILS
SHEETS = {PLAN: PLAN_FIELDS, TICKETS: TICKET_FIELDS, **DETAILS}
MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
DOC = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PKG = "http://schemas.openxmlformats.org/package/2006/relationships"
MAX_ROWS = 30000


def styles():
    """Text identifiers and native Excel indentation survive edits in the sample."""
    return ET.fromstring(f"""<styleSheet xmlns="{MAIN}">
        <fonts count="2"><font><sz val="11"/><name val="Calibri"/></font>
          <font><b/><color rgb="FFFFFFFF"/><sz val="11"/><name val="Calibri"/></font></fonts>
        <fills count="3"><fill><patternFill patternType="none"/></fill>
          <fill><patternFill patternType="gray125"/></fill>
          <fill><patternFill patternType="solid"><fgColor rgb="FF324ED3"/></patternFill></fill></fills>
        <borders count="1"><border/></borders>
        <cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>
        <cellXfs count="4">
          <xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>
          <xf numFmtId="0" fontId="1" fillId="2" borderId="0" xfId="0" applyAlignment="1">
            <alignment vertical="center" horizontal="center"/></xf>
          <xf numFmtId="49" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>
          <xf numFmtId="49" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1" applyAlignment="1">
            <alignment horizontal="left" indent="1"/></xf>
        </cellXfs>
        <cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>
    </styleSheet>""")


def workbook(data=None, *, legacy_plan=False):
    data = data or {}
    if data.keys() & {PLAN, TICKETS} and len(data) > 1:
        raise ValueError("排期、工单关联与旧版明细请分开导出")
    if data.keys() & DETAILS.keys():
        layout = DETAILS
    elif TICKETS in data:
        layout = {TICKETS: TICKET_FIELDS}
    else:
        fields = PAIRED_FIELDS if any(len(row) > 2 for row in data.get(PLAN, [])) else PLAN_FIELDS
        layout = {PLAN: LEGACY_PLAN_FIELDS if legacy_plan else fields}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        def emit(name, element):
            archive.writestr(name, ET.tostring(element, encoding="utf-8", xml_declaration=True))

        types = ET.Element("Types", xmlns="http://schemas.openxmlformats.org/package/2006/content-types")
        ET.SubElement(types, "Default", Extension="rels", ContentType="application/vnd.openxmlformats-package.relationships+xml")
        ET.SubElement(types, "Default", Extension="xml", ContentType="application/xml")
        mime = "application/vnd.openxmlformats-officedocument.spreadsheetml."
        ET.SubElement(types, "Override", PartName="/xl/workbook.xml", ContentType=mime+"sheet.main+xml")
        rels = ET.Element("Relationships", xmlns=PKG)
        ET.SubElement(rels, "Relationship", Id="rId1", Type=DOC+"/officeDocument", Target="xl/workbook.xml")
        emit("_rels/.rels", rels)
        book = ET.Element("workbook", {"xmlns": MAIN, "xmlns:r": DOC})
        tabs = ET.SubElement(book, "sheets")
        refs = ET.Element("Relationships", xmlns=PKG)
        ET.SubElement(types, "Override", PartName="/xl/styles.xml", ContentType=mime+"styles+xml")
        ET.SubElement(refs, "Relationship", Id="styles", Type=DOC+"/styles", Target="styles.xml")
        emit("xl/styles.xml", styles())
        for index, (title, fields) in enumerate(layout.items(), 1):
            ref = f"rId{index}"
            path = f"worksheets/sheet{index}.xml"
            ET.SubElement(tabs, "sheet", {"name": title, "sheetId": str(index), "r:id": ref})
            ET.SubElement(refs, "Relationship", Id=ref, Type=DOC+"/worksheet", Target=path)
            ET.SubElement(types, "Override", PartName="/xl/"+path, ContentType=mime+"worksheet+xml")
            sheet = ET.Element("worksheet", xmlns=MAIN)
            view = ET.SubElement(ET.SubElement(sheet, "sheetViews"), "sheetView", workbookViewId="0")
            ET.SubElement(view, "pane", ySplit="1", topLeftCell="A2", activePane="bottomLeft", state="frozen")
            cols = ET.SubElement(sheet, "cols")
            for i, field in enumerate(fields.split(), 1):
                width = 36 if field in ("版本号", "SR描述", "问题单标题") else 24
                style = "2" if title == TICKETS or field == "版本号" else "0"
                ET.SubElement(cols, "col", min=str(i), max=str(i), width=str(width), customWidth="1", style=style)
            rows = ET.SubElement(sheet, "sheetData")
            for n, values in enumerate([fields.split(), *data.get(title, [])], 1):
                row = ET.SubElement(rows, "row", r=str(n))
                if n == 1:
                    row.attrib.update(ht="24", customHeight="1")
                for j, value in enumerate(values):
                    value = str(value)
                    style = "1" if n == 1 else "2" if title == TICKETS else "0"
                    if n > 1 and fields == PLAN_FIELDS and j == 0:
                        style = "3" if value[:1].isspace() else "2"
                        value = value.strip()
                    cell = ET.SubElement(row, "c", r=f"{chr(65+j)}{n}", t="inlineStr", s=style)
                    ET.SubElement(ET.SubElement(cell, "is"), "t").text = value
            emit("xl/"+path, sheet)
        emit("xl/_rels/workbook.xml.rels", refs)
        emit("xl/workbook.xml", book)
        emit("[Content_Types].xml", types)
    return buf.getvalue()


def read_workbook(raw):
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            entries = archive.infolist()
            if len(entries) > 300 or sum(e.file_size for e in entries) > 32 * 1024**2:
                raise AppError(413, "工作簿过大，请分批导入")
            def xml(path):
                data = archive.read(path)
                if b"<!DOCTYPE" in data or b"\x00" in data:
                    raise AppError(400, "不支持此 XML 格式")
                return ET.fromstring(data)
            book = xml("xl/workbook.xml")
            props = book.find("{*}workbookPr")
            if props is not None and props.get("date1904") in ("true", "1"):
                raise AppError(400, "不支持 1904 日期系统，请使用标准模板")
            refs = {r.get("Id"): posixpath.normpath(posixpath.join("xl", r.attrib["Target"])).lstrip("/")
                    for r in xml("xl/_rels/workbook.xml.rels") if r.get("Type", "").endswith("/worksheet")}
            shared = []
            if "xl/sharedStrings.xml" in archive.namelist():
                shared = ["".join(t.text or "" for t in item.findall(".//{*}t"))
                          for item in xml("xl/sharedStrings.xml")]
            indented = set()
            if "xl/styles.xml" in archive.namelist():
                for index, xf in enumerate(xml("xl/styles.xml").findall("{*}cellXfs/{*}xf")):
                    align = xf.find("{*}alignment")
                    if align is not None and float(align.get("indent", "0")) > 0:
                        indented.add(index)
            result = {}
            count = 0
            sheets = book.findall(".//{*}sheet")
            for sheet in sheets:
                name = sheet.get("name")
                if name not in SHEETS and len(sheets) > 1:
                    continue
                path = refs[sheet.attrib["{"+DOC+"}id"]]
                if name in result or not path.startswith("xl/worksheets/"):
                    raise AppError(400, f"{name}：表名重复或路径异常")
                fields = SHEETS.get(name, "").split()
                rows = xml(path).findall(".//{*}row")
                if not rows:
                    raise AppError(400, f"{name} 第 1 行：缺少表头")
                for idx, row in enumerate(rows, 1):
                    line = int(row.get("r", idx))
                    cells = {}
                    child = False
                    for j, cell in enumerate(row.findall("{*}c")):
                        col = re.sub(r"\d+$", "", cell.get("r", chr(65+j)))
                        value = cell.findtext("{*}v", "")
                        if cell.get("t") == "inlineStr":
                            value = "".join(t.text or "" for t in cell.findall(".//{*}t"))
                        if cell.get("t") == "s":
                            if not 0 <= int(value) < len(shared):
                                raise ValueError
                            value = shared[int(value)]
                        if cell.get("t") == "e" or cell.find("{*}f") is not None:
                            field = fields[ord(col)-65] if len(col)==1 and "A" <= col < chr(65+len(fields)) else col
                            raise AppError(400, f"{name} 第 {line} 行 · {field}：请粘贴值，不支持公式或错误单元格")
                        if value.strip():
                            cells[col] = value.strip()
                            if idx > 1 and name == PLAN and col == "A":
                                child = value[:1].isspace() or int(cell.get("s", "0")) in indented
                    if idx == 1:
                        if name not in SHEETS:
                            if cells.get("A") == "版本号":
                                name = PLAN
                            elif cells.get("A") == "特性版本号":
                                name = TICKETS
                            else:
                                raise AppError(400, "请使用预计转测版本或工单关联模板")
                            fields = SHEETS[name].split()
                        out = result[name] = []
                    if idx == 1 and name == FEATURES and len(cells) == 7:
                        fields = fields[:-1]
                    if idx == 1 and name == TICKETS:
                        # Hand-built files may omit the trailing optional columns.
                        if 3 <= len(cells) < len(fields):
                            fields = fields[:len(cells)]
                    if idx == 1 and name == PLAN:
                        # Older three-column files remain readable. Identical time
                        # captions from hand-built sheets are disambiguated by position.
                        if [cells.get(c) for c in "ABC"] == LEGACY_PLAN_FIELDS.split():
                            fields = LEGACY_PLAN_FIELDS.split()
                        elif cells.get("A") == "主干分支版本号":
                            fields = PAIRED_FIELDS.split()
                            for col, prefix in (("B", "主干"), ("D", "特性")):
                                if cells.get(col) in ("转测时间", prefix+"分支转测时间"):
                                    cells[col] = prefix+"转测时间"
                        elif cells.get("B") == "预计转测时间":
                            cells["B"] = "转测时间"
                    if child and fields == PLAN_FIELDS.split():
                        cells["A"] = " " + cells["A"]
                    if any(len(c)!=1 or not "A" <= c < chr(65+len(fields)) for c in cells):
                        raise AppError(400, f"{name} 第 {line} 行：包含模板外字段")
                    values = [cells.get(chr(65+j), "") for j in range(len(fields))]
                    if idx == 1:
                        if values != fields or line != 1:
                            raise AppError(400, f"{name} 第 1 行：表头与模板不符，应为 {SHEETS[name]}")
                    elif cells:
                        count += 1
                        if count > MAX_ROWS:
                            raise AppError(413, "超过 30000 行，请分批导入")
                        out.append((line, dict(zip(fields, values))))
            if PLAN in result or TICKETS in result:
                if len(result) != 1:
                    raise AppError(400, "排期、工单关联与旧版明细请分开导入")
            elif not result:
                raise AppError(400, "请使用预计转测版本或工单关联模板")
            elif set(DETAILS) != set(result):
                raise AppError(400, "缺少工作表："+"、".join(k for k in DETAILS if k not in result))
            return result
    except (zipfile.BadZipFile, ET.ParseError, ValueError, IndexError, KeyError, RuntimeError, OverflowError) as exc:
        raise AppError(400, "无法读取工作簿，请使用未加密的 .xlsx 模板") from exc
