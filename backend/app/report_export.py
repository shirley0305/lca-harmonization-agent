"""报告草稿导出 Word（12/21）：标题页信息 + 每节一个标题和段落；核对没通过的数、没写成的节在正文里标出来。"""

import io
from datetime import UTC, datetime

from docx import Document
from docx.shared import Pt, RGBColor

from app.models import Datapoint

AMBER = RGBColor(0xB5, 0x70, 0x1C)
MUTED = RGBColor(0x7F, 0x8A, 0x84)


def to_docx(dp: Datapoint, sections: list[dict], summary: dict | None = None) -> bytes:
    doc = Document()
    doc.styles["Normal"].font.size = Pt(11)
    doc.add_heading(f"LCA report: {dp.name}", level=0)
    meta = doc.add_paragraph()
    meta.add_run(
        f"Project: {dp.project.name}\n"
        f"Functional unit: {dp.functional_unit or 'not set'}\n"
        f"Drafted: {datetime.now(UTC):%d %B %Y}"
    ).font.color.rgb = MUTED
    note = doc.add_paragraph()
    note.add_run(
        "Draft written by CRADLE's report agents from this study's results. Every number in the "
        "text was checked against the results; the ones that could not be found are marked. "
        "Review the text before using it."
    ).italic = True
    # editor 写的摘要放最前面（12/21）；全文提示只给研究员看，不进报告
    if summary and summary.get("text"):
        doc.add_heading("Executive summary", level=1)
        doc.add_paragraph(summary["text"])
        if summary.get("flags"):
            nums = ", ".join(f"{n:g}" for n in summary["flags"])
            r = doc.add_paragraph().add_run(
                f"Check: these numbers were not found in the sections: {nums}."
            )
            r.italic = True
            r.font.color.rgb = AMBER
    for i, s in enumerate(sections, start=1):
        doc.add_heading(f"{i} {s['title']}", level=1)
        if s.get("error"):
            p = doc.add_paragraph()
            r = p.add_run(f"This section was not written: {s['error']}")
            r.italic = True
            r.font.color.rgb = AMBER
            continue
        for para in (s.get("text") or "").split("\n\n"):
            if para.strip():
                doc.add_paragraph(para.strip())
        table = s.get("table")
        if table:  # 12/23：writer 给的小表，Word 里是真的表格
            cap = doc.add_paragraph()
            cap.add_run(
                f"Table {i}.1" + (f": {table['title']}" if table.get("title") else "")
            ).bold = True
            t = doc.add_table(rows=1, cols=len(table["columns"]))
            t.style = "Table Grid"
            for cell, name in zip(t.rows[0].cells, table["columns"], strict=True):
                cell.text = ""
                cell.paragraphs[0].add_run(name).bold = True
            for row in table["rows"]:
                for cell, value in zip(t.add_row().cells, row, strict=True):
                    cell.text = value
        if s.get("flags"):
            nums = ", ".join(f"{n:g}" for n in s["flags"])
            p = doc.add_paragraph()
            r = p.add_run(
                f"Check: these numbers were not found in the results: {nums}."
            )
            r.italic = True
            r.font.color.rgb = AMBER
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()
