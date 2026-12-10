"""Read-only plain-text previews for common repository documents."""
from pathlib import Path
import subprocess
import zipfile
import xml.etree.ElementTree as ET

SUFFIXES = {'.docx', '.odt', '.pdf'}
LIMIT = 512 * 1024
PDF_SCRIPT = """
ObjC.import('Foundation'); ObjC.import('PDFKit');
function run(args) {
  const doc = $.PDFDocument.alloc.initWithURL($.NSURL.fileURLWithPath(args[0]));
  if (!doc || doc.isNil() || doc.isLocked) throw Error('Cannot open this PDF (it may be locked).');
  const pages = Number(doc.pageCount);
  let text = '';
  for (let i = 0; i < Math.min(pages, 200); i++) {
    const page = doc.pageAtIndex(i).string;
    if (page && !page.isNil()) text += ObjC.unwrap(page) + '\\n\\n';
    if (text.length > 524288) throw Error('PDF text exceeds preview limit.');
  }
  if (!text.trim()) throw Error('This PDF has no selectable text.');
  return text.trim() + (pages > 200 ? '\\n\\n[First 200 pages shown]' : '');
}
"""


def extract(path: Path):
    if not path.is_file() or path.stat().st_size > 16 * 1024 * 1024:
        raise ValueError('Document must be a regular file of at most 16 MiB.')
    suffix = path.suffix.lower()
    if suffix == '.pdf':
        result = subprocess.run(['/usr/bin/osascript','-l','JavaScript','-',str(path)],
                                input=PDF_SCRIPT,capture_output=True,text=True,timeout=12)
        if result.returncode:
            raise ValueError(result.stderr.strip() or 'Cannot extract text from this PDF.')
        text = result.stdout
    elif suffix in ('.docx','.odt'):
        docx = suffix == '.docx'
        try:
            with zipfile.ZipFile(path) as archive:
                item=archive.getinfo('word/document.xml' if docx else 'content.xml')
                if item.file_size > 4*1024*1024:
                    raise ValueError('Document contents exceed preview limit.')
                xml=archive.read(item)
            if b'<!' in xml.upper():
                raise ValueError('Document markup cannot be previewed safely.')
            doc=ET.fromstring(xml)
        except (zipfile.BadZipFile,KeyError,ET.ParseError) as e:
            raise ValueError('Invalid document file.') from e
        ns='{http://schemas.openxmlformats.org/wordprocessingml/2006/main}' if docx else '{urn:oasis:names:tc:opendocument:xmlns:text:1.0}'
        text='\n\n'.join((''.join(x.text or '' for x in p.iter(ns+'t')) if docx else ''.join(p.itertext()))
                         for p in doc.iter() if p.tag==ns+'p' or (not docx and p.tag==ns+'h'))
    else:
        raise ValueError('Unsupported document type.')
    if len(text.encode()) > LIMIT:
        raise ValueError('Document text exceeds the 512 KiB preview limit.')
    return text
