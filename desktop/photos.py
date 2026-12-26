"""Read a single photo as an oriented, one-page local document."""
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

EXTENSIONS = {'.jpg', '.jpeg', '.png'}


def read_photo(path):
    from PIL import Image, ImageOps, UnidentifiedImageError
    try:
        with Image.open(path, formats=('JPEG', 'PNG')) as original:
            if getattr(original, 'is_animated', False):
                raise ValueError('暂不支持多帧图片，请先选择一帧另存为 JPG 或 PNG。')
            w, h = original.size
            if w*h > 64_000_000:
                raise ValueError('照片超过 6400 万像素，请缩小后重试。')
            if min(w,h)<32 or max(w,h)>5*min(w,h):
                raise ValueError('图片太小或过长，请按单页裁切后重试。')
            # Bound the JPEG decoder and preserve the camera orientation tag
            # until rotation. Composite transparent scans on white paper.
            original.thumbnail((3200,3200), Image.Resampling.LANCZOS)
            image = ImageOps.exif_transpose(original)
            if 'A' in image.getbands() or 'transparency' in image.info:
                rgba = image.convert('RGBA')
                image = Image.new('RGB', rgba.size, 'white')
                image.paste(rgba, mask=rgba.getchannel('A'))
            return image.convert('RGB')
    except (Image.DecompressionBombError, UnidentifiedImageError, SyntaxError, OSError) as exc:
        if isinstance(exc, PermissionError):
            raise
        raise ValueError('无法读取照片，请检查图片是否完整，或重新导出 JPG、PNG。') from exc


@contextmanager
def document(source):
    """Keep intermediate pixels private and discard the wrapper on every exit."""
    source = Path(source)
    if source.suffix.lower() == '.pdf':
        yield source
        return
    if source.suffix.lower() not in EXTENSIONS:
        raise ValueError('请选择 PDF、JPG 或 PNG 文件。')
    import pypdfium2 as pdf
    with TemporaryDirectory(prefix='pw-photo-') as tmp:
        path = Path(tmp)/'photo.pdf'
        image = read_photo(source)
        # Ignore unreliable camera DPI. Keep the full aspect ratio and scale
        # the long edge to the height of A4. Do not recompress as JPEG.
        scale = 842 / max(image.size)
        width, height = image.width * scale, image.height * scale
        with pdf.PdfDocument.new() as doc:
            page = doc.new_page(width,height)
            obj = pdf.PdfImage.new(doc)
            bitmap = pdf.PdfBitmap.from_pil(image)
            obj.set_bitmap(bitmap)
            obj.set_matrix(pdf.PdfMatrix().scale(width,height))
            page.insert_obj(obj)
            page.gen_content()
            doc.save(path)
            page.close()
            bitmap.close()
        image.close()
        yield path
