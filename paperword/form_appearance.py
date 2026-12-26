"""Preserve visible PDF signature widgets at their original page coordinates."""
from ctypes import byref, c_int
import math

import pypdfium2 as pdf

from .model import Box, Picture

api = pdf.raw


def enable_forms(document):
    # Initialize before opening any page. Never install a JavaScript platform.
    if document.get_formtype() == api.FORMTYPE_ACRO_FORM:
        document.init_forms(api.FPDF_FORMFILLINFO(version=2))


def _rectangles(raster, width, height, turn):
    hidden = api.FPDF_ANNOT_FLAG_INVISIBLE | api.FPDF_ANNOT_FLAG_HIDDEN | api.FPDF_ANNOT_FLAG_NOVIEW

    def device(x, y):
        dx, dy = c_int(), c_int()
        if not api.FPDF_PageToDevice(raster, 0, 0, width, height, turn,
                                     x, y, byref(dx), byref(dy)):
            raise ValueError('Unable to map form coordinates')
        return dx.value, dy.value

    for i in range(api.FPDFPage_GetAnnotCount(raster)):
        annot = api.FPDFPage_GetAnnot(raster, i)
        if not annot:
            continue
        try:
            if (api.FPDFAnnot_GetSubtype(annot) != api.FPDF_ANNOT_WIDGET
                    or api.FPDFAnnot_GetFlags(annot) & hidden
                    or api.FPDFAnnot_GetFormFieldType(raster.formenv, annot) != api.FPDF_FORMFIELD_SIGNATURE
                    or not api.FPDFAnnot_HasKey(annot, b'AP')):
                continue
            rect = api.FS_RECTF()
            if not api.FPDFAnnot_GetRect(annot, byref(rect)):
                continue
            x1, y1 = device(rect.left, rect.top)
            x2, y2 = device(rect.right, rect.bottom)
            box = Box(max(0,min(x1,x2)), max(0,min(y1,y2)), min(width,max(x1,x2)), min(height,max(y1,y2)))
            if box.w > 1 and box.h > 1:
                yield box
        finally:
            api.FPDFPage_CloseAnnot(annot)


def preserve_signatures(raster, page):
    if raster.formenv is None:
        return
    from .extract import encode
    scale = min(4., 8000/max(page.width,page.height), math.sqrt(16_000_000/(page.width*page.height)))
    w, h = math.ceil(page.width*scale), math.ceil(page.height*scale)
    turn = (page.rotation // 90) % 4
    found = False
    try:
        boxes = list(dict.fromkeys(_rectangles(raster,w,h,turn)))
        if not boxes:
            return
        if any(r.get('type') in ('photo-rectified','photo-book') for r in page.regions):
            page.warnings.append('纸面变形后无法可靠定位签章，请对照原 PDF。')
            return
        # Paint only the form layer. Rasterizing the page underneath it would
        # duplicate dates and labels already present as editable Word text.
        for box in boxes:
            bitmap = pdf.PdfBitmap.new_native(box.w,box.h,api.FPDFBitmap_BGRA)
            try:
                bitmap.fill_rect((0,0,0,0),0,0,box.w,box.h)
                api.FPDF_FFLDraw(raster.formenv,bitmap,raster,-box.left,-box.top,w,h,turn,api.FPDF_ANNOT)
                pixels = bitmap.to_numpy()
                if not pixels[:,:,3].any():
                    continue
                bounds = Box(box.left*page.width/w,box.top*page.height/h,
                             box.right*page.width/w,box.bottom*page.height/h)
                page.pictures.append(Picture(bounds,encode(pixels),'signature-appearance'))
                found = True
            finally:
                bitmap.close()
    except (ValueError, RuntimeError, pdf.PdfiumError):
        page.warnings.append('无法显示部分签名外观，请核对原 PDF。')
    if found:
        page.warnings.append('签章只保留原件中的可见外观，数字签名请在原 PDF 中验证。')
