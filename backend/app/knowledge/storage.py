import hashlib
import os
import re
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4
from zipfile import BadZipFile, ZipFile

from fastapi import HTTPException, UploadFile

from app.core.config import settings

OFFICE = {'docx': 'word/document.xml', 'xlsx': 'xl/workbook.xml', 'pptx': 'ppt/presentation.xml'}
MIME = {
    'docx': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
    'xlsx': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    'pptx': 'application/vnd.openxmlformats-officedocument.presentationml.presentation',
    'pdf': 'application/pdf', 'txt': 'text/plain', 'md': 'text/markdown',
    'png': 'image/png', 'jpg': 'image/jpeg', 'jpeg': 'image/jpeg',
}
MAGIC = {'pdf': b'%PDF-', 'png': b'\x89PNG\r\n\x1a\n', 'jpg': b'\xff\xd8\xff', 'jpeg': b'\xff\xd8\xff'}


@dataclass(frozen=True)
class StoredFile:
    storage_key: str
    original_filename: str
    parser_name: str
    mime_type: str
    file_size: int
    content_sha256: str


def path_for(key):
    if not re.fullmatch(r'[0-9a-f]{32}\.[a-z0-9]{2,4}', key):
        raise ValueError('invalid storage key')
    path = Path(settings.knowledge_storage_path) / key
    if path.is_symlink():
        raise ValueError('invalid storage path')
    return path


def remove(key):
    path_for(key).unlink(missing_ok=True)


def check_content(path, ext):
    with path.open('rb') as handle:
        head = handle.read(8192)
    if ext in OFFICE:
        try:
            with ZipFile(path) as archive:
                entries = archive.infolist()
                if len(entries) > 5000 or sum(i.file_size for i in entries) > 100 * 1024**2:
                    raise HTTPException(413, 'Office 文件解压后过大，请拆分后上传')
                names = set(archive.namelist())
                valid = (head.startswith(b'PK\x03\x04') and '[Content_Types].xml' in names
                         and names.intersection(OFFICE.values()) == {OFFICE[ext]}
                         and not any(i.flag_bits & 1 for i in entries))
        except (BadZipFile, ValueError, NotImplementedError):
            valid = False
    elif ext in MAGIC:
        valid = head.startswith(MAGIC[ext])
    else:
        valid = bool(head.strip()) and (head.startswith((b'\xff\xfe', b'\xfe\xff')) or
                (not any(b < 9 or 13 < b < 32 for b in head) and not head.startswith(tuple(MAGIC.values()) + (b'PK\x03\x04',))))
    if not valid:
        raise HTTPException(422, '文件内容与扩展名不符、已加密或文件为空，请检查原文件')


def save(upload: UploadFile):
    return save_stream(upload.filename, upload.content_type, upload.file)


def save_generated_markdown(title, content):
    from io import BytesIO
    return save_stream(title + '.md', 'text/markdown', BytesIO(content.encode('utf-8')))


def save_stream(filename, content_type, stream):
    name = (filename or '').strip()
    if not name or len(name) > 255 or re.search(r'[/\\:\x00-\x1f\x7f]', name):
        raise HTTPException(422, '文件名无效，请去掉路径和特殊字符')
    ext = Path(name).suffix.lower().lstrip('.')
    if ext not in MIME:
        raise HTTPException(415, '仅支持 PDF、DOCX、XLSX、PPTX、MD、TXT、PNG、JPG 和 JPEG')
    allowed = {MIME[ext], 'application/octet-stream', ''}
    if ext == 'md':
        allowed.update({'text/plain', 'text/x-markdown'})
    if ext in OFFICE:
        allowed.add('application/zip')
    if (content_type or '').split(';')[0].lower() not in allowed:
        raise HTTPException(415, '文件类型与扩展名不一致，请检查文件格式')
    limit = settings.knowledge_max_upload_size_mb
    key = f'{uuid4().hex}.{ext}'
    path = path_for(key)
    temp = path.with_suffix('.part')
    size, checksum = 0, hashlib.sha256()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with temp.open('xb') as handle:
            while block := stream.read(1024 * 1024):
                size += len(block)
                if size > limit * 1024**2:
                    raise HTTPException(413, f'单个文件不能超过 {limit} MiB')
                checksum.update(block)
                handle.write(block)
        check_content(temp, ext)
        os.replace(temp, path)
    except OSError:
        raise HTTPException(503, '原文件存储不可用，请联系管理员检查文档卷') from None
    finally:
        temp.unlink(missing_ok=True)
    return StoredFile(key, name, ext, MIME[ext], size, checksum.hexdigest())
