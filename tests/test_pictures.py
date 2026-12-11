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

class MessagePicturesTest(unittest.TestCase):
    def test_order_repetition_current_codex_and_claude(self):
        with tempfile.TemporaryDirectory() as d:
            folder=Path(d)
            (folder/'diagram.png').write_bytes(base64.b64decode(PNG))
            def item(kind, content):
                return dict(type='event_msg',payload=dict(type='item_completed',item=dict(type=kind,content=content)))
            records=[
                item('UserMessage',[dict(type='text',text='First upload'),dict(type='image',image_url=URI)]),
                dict(type='response_item',payload=dict(type='message',role='developer',content=[dict(type='input_text',text='hidden')])),
                item('AgentMessage',[dict(type='Text',text='Before ![diagram](diagram.png) after')]),
                dict(type='assistant',message=dict(content=[dict(type='thinking',thinking='hidden'),
                     dict(type='text',text='Again'),dict(type='image',source=dict(type='base64',media_type='image/png',data=PNG))]))]
            history=folder/'chat.jsonl'
            history.write_text(''.join(json.dumps(r)+'\n' for r in records)+'{"partial"')
            page=P.messages(history,folder)
            self.assertIsNone(page['before'])
            rows=page['rows']
            self.assertEqual([r['role'] for r in rows],['You','Agent','Agent'])
            blocks=rows[1]['blocks']
            self.assertEqual([blocks[0]['text'],blocks[1]['name'],blocks[2]['text']],['Before ','diagram.png',' after'])
            refs=[b['ref'] for r in rows for b in r['blocks'] if 'ref' in b]
            self.assertEqual(len(set(refs)),3)
            self.assertEqual([P.get_item(history,folder,r) for r in refs],[URI,folder/'diagram.png',URI])
            self.assertNotIn('hidden',json.dumps(rows))

    def test_page_boundary_and_codex_mirror_events(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as d:
            folder=Path(d)
            history=folder/'chat.jsonl'
            records=[]
            for word in ['same','same','last']:
                records.extend([dict(type='response_item',payload=dict(type='message',role='user',content=[
                    dict(type='input_text',text=word),dict(type='input_image',image_url=URI)])),
                    dict(type='event_msg',payload=dict(type='user_message',message=word,images=[URI]))])
            history.write_text(''.join(json.dumps(r)+'\n' for r in records))
            with patch.object(P,'PAGE_ROWS',1):
                rows=[];page=P.messages(history,folder)
                while True:
                    rows.extend(page['rows'])
                    if not page['before']:break
                    page=P.messages(history,folder,page['before'])
            self.assertEqual([r['blocks'][0]['text'] for r in rows],['last','same','same'])
            self.assertEqual(len(set(r['blocks'][1]['ref'] for r in rows)),3)
            with self.assertRaises(ValueError):P.messages(history,folder,'2')

    def test_full_size_transfer_uses_exact_original_and_refuses_changed_chat(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as d:
            folder=Path(d);history=folder/'chat.jsonl'
            raw=base64.b64decode(PNG)+b'\x00'*(1024*1024)
            (folder/'original.png').write_bytes(raw)
            history.write_text(json.dumps(dict(type='event_msg',payload=dict(type='user_message',local_images=['original.png'])))+'\n')
            with patch.object(P,'root',return_value=folder),patch.object(P,'live_history',return_value=('chat',history)):
                result=[P.main(['original','t1','chat','0-0',str(offset)]) for offset in (0,1024*1024)]
                self.assertEqual(b''.join(base64.b64decode(r['data']) for r in result),raw)
                self.assertEqual({r['digest'] for r in result},{hashlib.sha256(raw).hexdigest()})
                for args in [['messages','t1','wrong'],['original','t1','wrong','0-0','0']]:
                    with self.assertRaises(ValueError):P.main(args)
