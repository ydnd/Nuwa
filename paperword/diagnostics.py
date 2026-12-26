"""Local installation checks. Never open a user document or start Office."""
import hashlib
from importlib.util import find_spec
from pathlib import Path
import sys


def explain(exc):
    if type(exc).__name__ == 'PdfiumError':
        hint = {3: 'PDF 格式无效或文件已损坏，请确认原件能正常打开。',
                4: 'PDF 需要密码，当前版本不支持打开受密码保护的文件。',
                5: '此 PDF 的保护方式暂不支持。'}
        return hint.get(getattr(exc,'err_code',None),'无法打开 PDF，请检查文件是否完整。')
    if isinstance(exc,PermissionError):
        return '读写失败，请关闭已打开的成稿并检查文件夹权限。'
    if isinstance(exc,OSError) and getattr(exc,'errno',None)==28:
        return '可用磁盘空间不足，请更换输出目录或释放空间。'
    return str(exc)[:500] or type(exc).__name__


def weights(folder,expected):
    for name,digest in expected.items():
        file=folder/name
        if not file.is_file():return '未安装或缺少 '+name
        h=hashlib.sha256()
        try:
            with file.open('rb') as src:
                for block in iter(lambda:src.read(1024*1024),b''):
                    h.update(block)
        except OSError:return '无法读取 '+name
        if h.hexdigest()!=digest:return '文件校验不通过 '+name
    return '文件校验通过'


def word_status():
    if sys.platform!='win32':return '需要 Windows 桌面环境'
    if not find_spec('pythoncom') or not find_spec('win32com'):
        return '缺少 pywin32，请安装 .[word]'
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT,r'Word.Application\CLSID'):
            return '已检测到注册信息，未验证激活情况'
    except OSError:return '未检测到桌面 Word 注册信息'


def doctor():
    print('Python',sys.version.split()[0],sys.platform)
    try:
        from .engine import Options
        from docx import Document
        from io import BytesIO
        buf=BytesIO()
        Document().save(buf)
        buf.seek(0)
        Document(buf)
    except Exception as exc:
        print('核心依赖加载失败',explain(exc))
        print('请在源码目录运行 python -m pip install -e .')
        return 1
    print('核心依赖加载和 DOCX 内存读写通过')
    from .office import executable
    from .ocr import LocalOCR
    from .vision import FILES, LAYOUT, MATH, root
    from .figure_text import EN_FILE, EN_SHA
    from .scanmath16 import directory,HASHES
    status=0
    try:
        import cv2
        import numpy as np
        image=np.full((64,220,3),255,np.uint8)
        cv2.putText(image,'1250.00',(12,46),cv2.FONT_HERSHEY_SIMPLEX,1.4,(0,0,0),2)
        value,_=LocalOCR().read_cells([image])[0]
        if value!='1250.00':raise ValueError('合成金额复读结果不符')
        print('基础 OCR 金额复读通过')
    except Exception as exc:
        print('基础 OCR 自检失败',explain(exc))
        status=1
    print('Word（可选）',word_status())
    try:
        print('LibreOffice（可选）',executable().name,'已找到，未启动')
    except (ValueError,OSError):
        print('LibreOffice（可选） 未找到可用程序')
    print('额外模型均为可选项，未安装时仍可使用普通转换。')
    for title,folder,files in [
        ('增强版面',root()/LAYOUT,{'inference.onnx':FILES['inference.onnx']}),
        ('基础扫描公式',directory(),HASHES),
        ('增强扫描公式',root()/MATH,{k:v for k,v in FILES.items() if k!='inference.onnx'}),
        ('英文图内标签',root(),{EN_FILE:EN_SHA}),
        ('快速草稿',root(),{'PP-OCRv6_rec_tiny.onnx':'e16e242de5937ad92609223f19bc2aff3727ee40b095f996907c24749bad251b'}),
    ]:
        print(title,weights(Path(folder),files))
    return status
