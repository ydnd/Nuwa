"""Accelerate ordinary numeric operands without replacing PDFMiner's interpreter."""
from types import FunctionType
import re
from pdfminer.pdfinterp import PDFContentParser, PDFPageInterpreter
from pdfminer.psparser import KWD,LIT
from pdfplumber.page import PDFPageAggregatorWithMarkedContent

# Strict subset of the content syntax. Delimiters, inline images, literal
# strings with escapes, composite objects and buffer edges stay with PDFMiner.
_token=re.compile(rb'[ \t\r\n]*(?:([-+]?(?:[0-9]{1,15}(?:\.[0-9]{0,15})?|\.[0-9]{1,15}))|'
                  rb'([A-Za-z]{1,4}\*?)|/([a-zA-Z0-9_.+-]{1,36})|'
                  rb'<((?:[a-fA-F0-9]{2}){1,256})>|\(([^()\\\r\n]{0,160})\))(?=[ \t\r\n\[\]()<>/%])')

class Content(PDFContentParser):
    def nextobject(self):
        if (self.results or self._tokens or self.eof or self.context or self.curstack
                or self._parse1!=self._parse_main):
            return super().nextobject()
        m=_token.match(self.buf,self.charpos)
        if not m:return super().nextobject()
        kind=m.lastindex
        value=m[kind]
        if kind==1:
            obj=float(value) if b'.' in value else int(value)
        elif kind==2:
            if value in (b'BI',b'ID',b'EI',b'true',b'null'):return super().nextobject()
            obj=KWD(value)
        elif kind==3:obj=LIT(value.decode('ascii'))
        elif kind==4:obj=bytes.fromhex(value.decode('ascii'))
        else:obj=value
        self.charpos=m.end()
        return self.bufpos+m.start(kind)-(kind>=3),obj


class Interpreter(PDFPageInterpreter):
    # The library constructs its parser inside execute and has no factory hook.
    # Bind only this subclass to the small-token reader. No global monkey patch.
    # Keep the installed library's stream, nesting and recursion checks unchanged.
    _fn=PDFPageInterpreter.execute
    execute=FunctionType(_fn.__code__,dict(_fn.__globals__,PDFContentParser=Content),
                         _fn.__name__,_fn.__defaults__,_fn.__closure__)


def prepare(pg):
    if hasattr(pg,'_layout'):return
    try:
        device=PDFPageAggregatorWithMarkedContent(pg.pdf.rsrcmgr,pageno=pg.page_number,laparams=pg.pdf.laparams)
        Interpreter(pg.pdf.rsrcmgr,device).process_page(pg.page_obj)
        pg._layout=device.get_result()
    except Exception:
        # An unsupported PDF or library version goes through the normal loader.
        return
