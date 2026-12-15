from .parsers import text, office, ocr
from .errors import IngestionError, LeaseLost

PARSERS = {'txt': text.plain, 'md': text.markdown, 'docx': office.word, 'xlsx': office.excel,
           'pptx': office.slides, 'pdf': ocr.pdf, 'png': ocr.image, 'jpg': ocr.image, 'jpeg': ocr.image}


def parse(path, ext, report, provider=None):
    parser = PARSERS.get(ext)
    if not parser:
        raise IngestionError('unsupported_format', '暂不支持该文件格式')
    try:
        args = (provider or ocr.Tesseract(), report) if parser in (ocr.pdf, ocr.image) else ()
        blocks, length = [], 0
        for block in parser(path, *args):
            length += len(block.text)
            if length > 8_000_000 or len(blocks) >= 20000:
                raise IngestionError('text_too_large', '解析内容过多，请拆分文档后上传')
            blocks.append(block)
        return blocks
    except (IngestionError, LeaseLost):
        raise
    except Exception:
        raise IngestionError('parse_failed', '文档解析失败，请检查文件格式、编码或加密状态') from None
