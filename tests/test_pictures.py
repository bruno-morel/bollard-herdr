import base64
import hashlib
from importlib.machinery import SourceFileLoader
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

def load():
    loader=SourceFileLoader("picture",str(Path(__file__).with_name("repo-picture")))
    spec=importlib.util.spec_from_loader(loader.name,loader)
    m=importlib.util.module_from_spec(spec)
    loader.exec_module(m)
    return m
P=load()
PNG='iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jP1sAAAAASUVORK5CYII='
URI='data:image/png;base64,'+PNG

class PicturesTest(unittest.TestCase):
    def test_only_structured_chat_attachments_with_stable_offsets(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); (root/'one.png').write_bytes(base64.b64decode(PNG))
            chat=root/'chat.jsonl'
            records=[dict(type='response_item',payload=dict(type='message',role='user',content=[dict(type='input_image',image_url=URI)])),
                     dict(type='event_msg',payload=dict(type='user_message',images=[URI],local_images=['one.png'])),
                     dict(type='event_msg',payload=dict(type='agent_message',message='view_image ../../secret.png'))]
            chat.write_bytes(b'bad json\n'+b''.join(json.dumps(r).encode()+b'\n' for r in records))
            recent=P.recent(chat,root)
            self.assertEqual([m['name'] for m,_ in recent],['Attached image','one.png'])
            for item,v in recent:
                self.assertEqual(P.get_item(chat,root,item['ref']),v)
            with self.assertRaises(ValueError):P.get_item(chat,root,'2-0')

    def test_markdown_only_previews_an_explicit_worktree_image(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); (root/'one image.png').touch()
            rec={'type':'event_msg','payload':{'type':'agent_message','message':'![Preview](one%20image.png) ![External](https://example.org/a.png)'}}
            self.assertEqual(P.entries(rec,root),[('one image.png',root/'one image.png')])

    def test_symlinks_escape_metadata_and_non_images_are_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); (root/'real.png').write_bytes(b'foo')
            (root/'link.png').symlink_to(root/'real.png')
            for path in ['../real.png','.git/logo.png','link.png','foo.txt','/outside.png']:
                with self.assertRaises((ValueError, RuntimeError,OSError)):P.attached_file(root,path)
            self.assertEqual(P.workspace_file(root,'real.png'),root/'real.png')

    def test_private_mobile_upload_can_only_be_referenced_by_chat(self):
        with tempfile.TemporaryDirectory() as d:
            import secrets
            import shutil
            parent=Path(tempfile.gettempdir())/('heeler.'+secrets.token_hex(4))
            parent.mkdir(mode=0o700)
            self.addCleanup(shutil.rmtree,parent)
            staged=Path(parent)/'stage-aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee'/'image.jpg'
            staged.parent.mkdir();staged.write_bytes(b'img')
            self.assertEqual(P.attached_file(Path(d),str(staged)).resolve(),staged.resolve())
            with self.assertRaises(ValueError):P.workspace_file(Path(d),str(staged))
            Path(parent).chmod(0o755)
            with self.assertRaises(ValueError):P.attached_file(Path(d),str(staged))

    @unittest.skipUnless(Path('/usr/bin/sips').exists(),'macOS raster decoder')
    def test_preview_reencodes_as_bounded_jpeg(self):
        out=P.preview(URI,'thumb');data=base64.b64decode(out['data'],validate=True)
        self.assertTrue(data.startswith(b'\xff\xd8'))
        self.assertEqual(hashlib.sha256(data).hexdigest(),out['digest'])
