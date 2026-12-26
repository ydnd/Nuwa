"""One local LibreOffice process, launched by its bundled python, with a per-job pipe."""
import os
import json
import secrets
import subprocess
import sys
import time
from pathlib import Path

def serve():
    import uno
    from com.sun.star.beans import PropertyValue
    from com.sun.star.lang import DisposedException
    def prop(k,v):
        x=PropertyValue()
        x.Name,x.Value=k,v
        return x
    pipe='pipe,name=pw'+secrets.token_hex(18)+';urp;'
    args=[sys.argv[1],'-env:UserInstallation='+sys.argv[2],'--headless','--nologo','--norestore',
          '--nodefault','--nofirststartwizard','--accept='+pipe+'StarOffice.ComponentContext']
    desk=None
    app=subprocess.Popen(args,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    try:
        ctx=uno.getComponentContext()
        resolve=ctx.ServiceManager.createInstanceWithContext('com.sun.star.bridge.UnoUrlResolver',ctx)
        until=time.monotonic()+28
        while True:
            try:
                remote=resolve.resolve('uno:'+pipe+'StarOffice.ComponentContext')
                break
            except Exception:
                if app.poll() is not None or time.monotonic()>until:
                    raise
                time.sleep(.12)
        desk=remote.ServiceManager.createInstanceWithContext('com.sun.star.frame.Desktop',remote)
        print('PWOK',flush=True)
        for s in sys.stdin:
            a,b=json.loads(s)
            doc=desk.loadComponentFromURL(Path(a).as_uri(),'_blank',0,(
                prop('Hidden',True),prop('ReadOnly',True),prop('UpdateDocMode',0),prop('MacroExecutionMode',0)))
            if not doc:
                raise RuntimeError('Cannot load DOCX')
            stored=False
            try:
                settings=uno.Any('[]com.sun.star.beans.PropertyValue',(prop('ExportBookmarksToPDFDestination',True),))
                doc.storeToURL(Path(b).as_uri(),(prop('FilterName','writer_pdf_Export'),prop('FilterData',settings)))
                stored=True
            finally:
                try:doc.close(True)
                except DisposedException:
                    if not stored:raise
                    # Synchronous export finished, but this process cannot serve
                    # the next document. Parent must independently check the PDF.
                    print('PWEXPORTED',flush=True)
                    return
            print('PWOK',flush=True)
    finally:
        if desk:
            try:
                desk.terminate()
            except Exception:
                # The office process may already have exited.
                pass
        try:
            app.wait(timeout=12)
        except subprocess.TimeoutExpired:
            app.terminate()

if __name__=='__main__':
    serve()
