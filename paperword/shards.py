"""Split temporary Word proofs at explicit, self-contained page sections.

No splitting is used for the final saved document or the final Word verification.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED
from lxml import etree as et
from docx.oxml.ns import qn


def partition(count,lanes):
    return [(i*count//lanes,(i+1)*count//lanes) for i in range(lanes)]


def split_docx(path,count,lanes):
    """Keep the section properties with the preceding page, including its own footer."""
    path=Path(path)
    with ZipFile(path) as z:
        root=et.fromstring(z.read("word/document.xml"))
        body=root.find(qn("w:body"))
        ends=[]
        parts=list(body)
        for i,node in enumerate(parts):
            if node.tag==qn("w:sectPr") or node.find(qn("w:pPr")+"/"+qn("w:sectPr")) is not None:
                ends.append(i+1)
        if len(ends)!=count or not ends or ends[-1]!=len(parts) or parts[-1].tag!=qn("w:sectPr"):
            raise ValueError("分节数不符，无法并行回印")
        others=[(k,z.read(k)) for k in z.namelist() if k!="word/document.xml"]
        out=[]
        breaks=[0]+ends
        for n,(a,b) in enumerate(partition(count,lanes)):
            body.clear()
            body.extend(parts[breaks[a]:breaks[b]])
            if b!=count:
                # Transfer the next-page section break into the final sectPr.
                # Its one-point spacer paragraph must remain in the document.
                sec=body[-1].find(qn("w:pPr")+"/"+qn("w:sectPr"))
                body.append(sec)
            file=path.with_name(f"{path.stem}-part{n}.docx")
            with ZipFile(file,"w",ZIP_DEFLATED,compresslevel=1) as dst:
                for name,blob in others:
                    dst.writestr(name,blob)
                dst.writestr("word/document.xml",et.tostring(root,encoding="UTF-8",xml_declaration=True,standalone=True))
            out.append((file,b-a))
    return out


class WordLane:
    """One COM apartment per worker. Start, use and quit its own isolated Word on that thread."""
    def __init__(self,session_class):
        self.pool=ThreadPoolExecutor(max_workers=1,thread_name_prefix="paperword")
        self.session_class=session_class
        self.session=None

    def _print(self,path,count):
        if self.session is None:
            self.session=self.session_class().__enter__()
        return self.session._print(path,count)

    def submit(self,*args):
        return self.pool.submit(self._print,*args)

    def close(self):
        try:
            if self.session is not None:
                self.pool.submit(self.session.__exit__,None,None,None).result()
        finally:
            self.pool.shutdown(wait=True)
