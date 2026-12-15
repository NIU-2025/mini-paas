import re

from . import Block


def word(path):
    from docx import Document
    from docx.table import Table

    headings, lines = {}, []
    for index, item in enumerate(Document(path).iter_inner_content(), 1):
        table = isinstance(item, Table)
        heading = not table and re.match(r'(?:Heading|标题)\s*(\d+)', item.style.name, re.I)
        if (heading or table) and lines:
            yield Block('\n\n'.join(lines), {'heading': ' / '.join(headings.values())})
            lines = []
        if table:
            text = '\n'.join('\t'.join(c.text for c in row.cells) for row in item.rows)
            yield Block(text, {'heading': ' / '.join(headings.values()), 'table': index})
        else:
            if heading:
                level = int(heading[1])
                headings = {k: v for k, v in headings.items() if k < level}
                headings[level] = item.text[:256]
            lines.append(item.text)
    if lines:
        yield Block('\n\n'.join(lines), {'heading': ' / '.join(headings.values())})


def excel(path):
    from openpyxl import load_workbook
    from openpyxl.utils import get_column_letter

    book = load_workbook(path, data_only=True, read_only=True, keep_links=False)
    try:
        for sheet in book:
            sheet.reset_dimensions()
            lines = []
            for row, values in enumerate(sheet.iter_rows(values_only=True), 1):
                cells = [f'{get_column_letter(i)}{row}={value}' for i, value in enumerate(values, 1)
                         if value is not None]
                if cells:
                    if not lines:
                        start = row
                    lines.append('\t'.join(cells))
                if lines and (not cells or len(lines) == 40):
                    yield Block('\n'.join(lines), {'sheet': sheet.title, 'rows': [start, row if cells else row-1]})
                    lines = []
            if lines:
                yield Block('\n'.join(lines), {'sheet': sheet.title, 'rows': [start, row]})
    finally:
        book.close()


def slides(path):
    from pptx import Presentation

    def text(shapes):
        for shape in shapes:
            if shape.has_table:
                for row in shape.table.rows:
                    yield '\t'.join(cell.text for cell in row.cells)
            elif shape.has_text_frame:
                yield shape.text
            elif hasattr(shape, 'shapes'):
                yield from text(shape.shapes)

    for number, slide in enumerate(Presentation(path).slides, 1):
        yield Block('\n'.join(text(slide.shapes)), {'slide': number})
