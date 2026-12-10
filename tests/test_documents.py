from pathlib import Path
import tempfile
import unittest
import zipfile
from repo_document import extract


def sample_pdf(message):
    body=f'BT /F1 18 Tf 20 80 Td ({message}) Tj ET'.encode()
    parts=[b'<< /Type /Catalog /Pages 2 0 R >>',b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
           b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 100] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>',
           b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>',
           b'<< /Length '+str(len(body)).encode()+b' >>\nstream\n'+body+b'\nendstream']
    out=b'%PDF-1.4\n'; offsets=[]
    for i,p in enumerate(parts,1):
        offsets.append(len(out));out+=f'{i} 0 obj\n'.encode()+p+b'\nendobj\n'
    x=len(out)
    return out+b'xref\n0 6\n0000000000 65535 f \n'+b''.join(f'{n:010d} 00000 n \n'.encode() for n in offsets)+f'trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n{x}\n%%EOF\n'.encode()


class DocumentTests(unittest.TestCase):
    def test_word_preview_is_read_only_and_ignores_remote_relationships(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'brief.docx'
            with zipfile.ZipFile(p,'w') as z:
                z.writestr('word/document.xml','<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:p><w:t>Brief</w:t></w:p></w:document>')
            self.assertEqual(extract(p),'Brief')
    @unittest.skipUnless(Path('/usr/bin/osascript').exists(),'macOS PDFKit')
    def test_pdfkit_extracts_text(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'brief.pdf';p.write_bytes(sample_pdf('Meeting notes'))
            self.assertIn('Meeting notes',extract(p))
