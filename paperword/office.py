"""Headless LibreOffice proofs from generated DOCX files in a disposable user profile."""
from pathlib import Path
from tempfile import TemporaryDirectory
from shutil import which
import os
import subprocess
import json
import queue
import threading

from docx.oxml.ns import qn
from .audit import groups
from .word import Printout
from .writer import tag


def executable():
    explicit=os.environ.get('PAPERWORD_SOFFICE')
    if explicit:
        path=Path(explicit)
        if path.is_absolute() and path.is_file():
            return path
        raise ValueError('PAPERWORD_SOFFICE 请指定 LibreOffice 程序绝对路径')
    names=['soffice.com','soffice.exe'] if os.name=='nt' else ['libreoffice','soffice']
    directories=[]
    if os.name=='nt':
        for env in ('PROGRAMFILES','PROGRAMFILES(X86)'):
            if os.getenv(env):
                directories.append(Path(os.environ[env])/'LibreOffice/program')
        try:
            import winreg
            for root in (winreg.HKEY_CURRENT_USER,winreg.HKEY_LOCAL_MACHINE):
                try:
                    with winreg.OpenKey(root,r'SOFTWARE\LibreOffice\UNO\InstallPath') as key:
                        directories.append(Path(winreg.QueryValue(key,None)))
                except OSError:
                    pass
        except ImportError:
            pass
    else:
        directories.append(Path('/Applications/LibreOffice.app/Contents/MacOS'))
    for d in directories:
        for name in names:
            f=d/name
            if f.is_file():
                return f
    for name in names:
        f=which(name)
        if f and Path(f).resolve().parent!=Path.cwd().resolve():
            return Path(f)
    raise FileNotFoundError('未找到 LibreOffice。可配置 PAPERWORD_SOFFICE，或选择普通转换。')


def marked_doc(doc,path,expected):
    """Place collapsed section markers before text, even for a long first paragraph."""
    markers=[]
    try:
        n=0
        for n,section in enumerate(groups(doc),1):
            anchor=next(e for node in section for e in node.iter(qn('w:p')))
            start=tag('bookmarkStart',id=n)
            start.set(qn('w:name'),f'pwsec{n}')
            end=tag('bookmarkEnd',id=n)
            pos=1 if len(anchor) and anchor[0].tag==qn('w:pPr') else 0
            for index,item in enumerate((start,end),pos):
                anchor.insert(index,item)
                markers.append(item)
        if n!=expected:
            raise ValueError('临时校样的分节数异常')
        doc.save(path)
    finally:
        for item in markers:
            item.getparent().remove(item)


def spans_from_pdf(path,sections):
    from pypdf import PdfReader
    with path.open('rb') as f:
        doc=PdfReader(f)
        count=len(doc.pages)
        named={k.lstrip('/'):doc.get_destination_page_number(v) for k,v in doc.named_destinations.items()
               if k.lstrip('/').startswith('pwsec')}
    starts=[named.get('pwsec'+str(n)) for n in range(1,sections+1)]
    if not named and count==sections:
        starts=list(range(sections))
    if not starts or starts[0]!=0 or any(x is None for x in starts):
        raise ValueError('LibreOffice 未保留校样分节标记，停止选版以免页码错位')
    spans=list(zip(starts,starts[1:]+[count]))
    if any(a>=b for a,b in spans):
        raise ValueError('LibreOffice 回印页序异常，无法安全校正')
    return spans


class LibreOffice:
    name='LibreOffice'
    def __init__(self,reuse=True):
        self.reuse=reuse
        self.helper=None
        self.attempted=False
        self.restarts=0
        self.fallback=None

    def __enter__(self):
        self.binary=executable()
        self.temp=TemporaryDirectory(prefix='pw-lo-')
        self.profile=Path(self.temp.name).resolve().as_uri()
        try:
            self.build=self._run(['--version'],30).strip().splitlines()[-1][:78]
        except Exception:
            self.temp.cleanup()
            raise
        return self

    def _run(self,args,timeout):
        result=subprocess.run([str(self.binary),'-env:UserInstallation='+self.profile,
                '--headless','--nologo','--norestore','--nodefault','--nofirststartwizard',*args],
                stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=timeout,
                creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        if result.returncode:
            raise RuntimeError('LibreOffice 导出失败 '+result.stderr.decode('utf8','replace')[-250:])
        return result.stdout.decode('utf8','replace') or 'LibreOffice'

    def __exit__(self,*args):
        self._stop()
        self.temp.cleanup()

    def _stop(self):
        child,self.helper=self.helper,None
        if child is not None:
            try:
                child.stdin.close()
            except OSError:
                pass
            try:
                child.wait(timeout=18)
            except subprocess.TimeoutExpired:
                child.terminate()
                child.wait(timeout=10)
            child.stdout.close()

    def _response(self,timeout):
        try:
            line=self.messages.get(timeout=timeout)
        except queue.Empty:
            raise TimeoutError('LibreOffice 回印超时')
        if line=='PWEXPORTED':return line
        if line!='PWOK':
            raise RuntimeError('LibreOffice 本地桥接不可用')

    def _connect(self):
        self.attempted=True
        helper=Path(__file__).with_name('uno_pipe.py').resolve()
        python=self.binary.with_name('python.exe' if os.name=='nt' else 'python')
        if self.reuse and python.is_file() and not helper.is_file():
            from importlib.resources import files
            asset=files('paperword').joinpath('uno_pipe.py')
            if asset.is_file():
                helper=Path(self.temp.name)/'uno_pipe.py'
                helper.write_bytes(asset.read_bytes())
        if not self.reuse or not helper.is_file() or not python.is_file():
            return
        self.messages=queue.Queue()
        child=self.helper=subprocess.Popen([str(python),str(helper),str(self.binary),self.profile],
            stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
            text=True,encoding='ascii',errors='replace',cwd=self.temp.name,
            creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        def watch(messages):
            try:
                for line in child.stdout:
                    if line.strip() in ('PWOK','PWEXPORTED'):
                        messages.put(line.strip())
            finally:
                messages.put(None)
        threading.Thread(target=watch,args=(self.messages,),daemon=True).start()
        self._response(40)

    def prepare(self):
        """Start the private pipe while the caller parses pages."""
        if self.attempted:return
        try:
            self._connect()
        except (OSError,RuntimeError,subprocess.SubprocessError) as exc:
            self.fallback=type(exc).__name__
            self._stop()

    def _export(self,docx,pdf,sections):
        self.prepare()
        while self.helper:
            try:
                self.helper.stdin.write(json.dumps([str(docx),str(pdf)])+'\n')
                self.helper.stdin.flush()
                signal=self._response(max(100,sections*5))
                if signal=='PWEXPORTED':
                    self._stop()
                    self.fallback='closed-after-export'
                    # The next render gets its own new pipe. This does not
                    # retry or re-export the completed document.
                    self.restarts+=1
                    self.attempted=False
                    try:
                        spans_from_pdf(pdf,sections)
                        return
                    except Exception:
                        # A partial export is never accepted as a proof.
                        break
                if pdf.is_file():
                    return
                break
            except (OSError,RuntimeError,subprocess.SubprocessError) as exc:
                self.fallback=type(exc).__name__
                self._stop()
                # A single lost pipe must not force every later page to
                # launch a separate office process. Retry at most once.
                if self.restarts:break
                self.restarts+=1
                self.attempted=False
                if pdf.exists():break
                self.prepare()
        self._run(['--convert-to','pdf:writer_pdf_Export:{"ExportBookmarksToPDFDestination":{"type":"boolean","value":"true"}}',
                   '--outdir',str(docx.parent),str(docx)],max(100,sections*5))

    def render(self,doc,folder,stem,sections):
        root=Path(folder).resolve()
        docx=root/(stem+'.docx')
        pdf=docx.with_suffix('.pdf')
        marked_doc(doc,docx,sections)
        self._export(docx,pdf,sections)
        if not pdf.is_file():
            raise RuntimeError('LibreOffice 没有生成有效的打印稿')
        return Printout(pdf,spans_from_pdf(pdf,sections),self.build)
