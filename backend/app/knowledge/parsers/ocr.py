import subprocess
from typing import Protocol

from app.core.config import settings
from . import Block
from ..errors import IngestionError, LeaseLost


class OCRProvider(Protocol):
    def recognize(self, image: bytes) -> str: ...


class Tesseract:
    def recognize(self, image):
        if settings.ocr_backend != 'tesseract':
            raise IngestionError('ocr_config', '请检查 OCR 引擎配置')
        result = subprocess.run(['tesseract', 'stdin', 'stdout', '-l', settings.ocr_languages],
                                input=image, capture_output=True, timeout=90, check=True)
        return result.stdout.decode('utf-8').strip()


def recognize(provider, render, page, total, report):
    report(page, total, 'running', None)
    try:
        text = provider.recognize(render())
    except Exception:
        message = f'第 {page} 页文字识别失败，请检查图片、OCR 语言包和资源限制'
        report(page, total, 'failed', message)
        raise IngestionError('ocr_failed', message) from None
    report(page, total, 'succeeded' if text else 'empty', None)
    return text


def image(path, provider, report):
    from PIL import Image
    with Image.open(path) as img:
        if img.width * img.height > 24000000:
            raise IngestionError('image_too_large', '图片像素过多，请缩小后上传')
        img.verify()
    yield Block(recognize(provider, path.read_bytes, 1, 1, report), {'page': 1, 'ocr': True})


def pdf(path, provider, report):
    from pypdf import PdfReader
    import pymupdf

    with path.open('rb') as handle, pymupdf.open(path) as renderer:
        reader = PdfReader(handle)
        if reader.is_encrypted:
            raise IngestionError('encrypted_pdf', '请解除 PDF 加密后上传')
        pages = len(reader.pages)
        if pages > settings.knowledge_max_pages:
            raise IngestionError('page_limit', 'PDF 页数超限，请拆分文件')
        for number, page in enumerate(reader.pages, 1):
            text = page.extract_text() or ''
            usable = sum(c.isalnum() for c in text)
            needs_ocr = not usable or (usable < 16 and renderer[number-1].get_images())
            if needs_ocr:
                def render():
                    source = renderer[number-1]
                    scale = min(2.5, 3500 / max(source.rect.width, source.rect.height))
                    pix = source.get_pixmap(matrix=pymupdf.Matrix(scale, scale), colorspace=pymupdf.csGRAY)
                    return pix.tobytes('png')
                text = recognize(provider, render, number, pages, report) or text
            yield Block(text, {'page': number, 'ocr': bool(needs_ocr)})
