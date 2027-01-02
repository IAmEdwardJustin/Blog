"""Read only a bounded first worksheet in the local studio."""
import base64
import datetime
import io
import zipfile

def sheet(data):
    from openpyxl import load_workbook
    raw = base64.b64decode(data, validate=True)
    if len(raw) > 4_000_000:
        raise ValueError("文件过大")
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        if len(z.infolist()) > 500 or sum(x.file_size for x in z.infolist()) > 16_000_000:
            raise ValueError("解压后超出限制")
    book = load_workbook(io.BytesIO(raw), read_only=True, keep_links=False)
    try:
        ws = book.worksheets[0]
        ws.reset_dimensions()
        result = []
        for i, row in enumerate(ws.rows, 1):
            if i > 201 or len(row) > 100:
                raise ValueError("请选择不超过 200 行数据、100 列的工作表")
            values = []
            for cell in row:
                if cell.data_type in ("f", "e"):
                    raise ValueError(f"第 {i} 行含公式或错误，请粘贴为值")
                v = cell.value
                if isinstance(v, datetime.datetime) and not v.time().isoformat().strip("0:"):
                    v = v.date()
                values.append("" if v is None else str(v))
            result.append(values)
        width = max(map(len, result), default=0)
        return [r + [""] * (width-len(r)) for r in result]
    finally:
        book.close()
