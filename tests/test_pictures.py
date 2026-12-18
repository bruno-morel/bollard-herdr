import base64
import hashlib
from importlib.machinery import SourceFileLoader
import importlib.util
import json
from pathlib import Path
import sys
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
    def test_clickable_local_image_link_and_external_fallback(self):
        with tempfile.TemporaryDirectory() as d:
            folder=Path(d);img=folder/'result.png';img.touch()
            record=dict(type='event_msg',payload=dict(type='agent_message',message=
                '[Result](result.png) then ![Result](./result.png) [original](./result.png) ![Outside](https://example.org/a.png)'))
            role,blocks=P.message(record,folder)
            self.assertEqual(role,'Agent')
            self.assertEqual([p.source for p in blocks if isinstance(p,P.Picture)],[img,img])
            self.assertIn('[Outside](https://example.org/a.png)',blocks)
            self.assertEqual(P.parse(json.dumps(record).encode(),folder),P.entries(record,folder))

    def test_image_syntax_in_code_examples_stays_text(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);(root/'one.png').touch()
            text='Inline `![demo](one.png)` and a fenced example:\n```md\n![demo](one.png)\n```\n![real](one.png)'
            record=dict(type='event_msg',payload=dict(type='agent_message',message=text))
            self.assertEqual(P.entries(record,root),[P.Picture('one.png',root/'one.png')])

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
                source=P.main(['original-file','original.png','0'])
                self.assertEqual(source,result[0])
                for args in [['original-file','../outside.png','0'],['original-file','original.png','-1']]:
                    with self.assertRaises((RuntimeError,ValueError)):P.main(args)
                for args in [['original','t1','wrong','0-0','0']]:
                    with self.assertRaises(ValueError):P.main(args)


    @unittest.skipUnless(Path('/usr/bin/sips').exists(),'macOS native thumbnail')
    def test_inline_markdown_uses_ignored_small_preview_and_actual_source(self):
        import subprocess
        with tempfile.TemporaryDirectory() as d:
            folder=Path(d).resolve()
            subprocess.run(['git','init','-q',d],check=True)
            image=folder/'wide (1).png';image.write_bytes(base64.b64decode(PNG))
            with self.assertRaises(ValueError):P.inline_markdown(folder,image.name)
            (folder/'.gitignore').write_text('/scratch/\n')
            markup=P.inline_markdown(folder,image.name)
            self.assertEqual(markup,P.inline_markdown(folder,image.name))
            previews=list((folder/'scratch/.bollard-thumbnails').glob('*.jpg'))
            self.assertEqual(len(previews),1)
            self.assertIn('[Open original](./wide%20%281%29.png)',markup)
            self.assertEqual(P.entries(dict(type='event_msg',payload=dict(type='agent_message',message=markup)),folder),
                             [P.Picture(image.name,image)])
            self.assertTrue(previews[0].read_bytes().startswith(b'\xff\xd8'))

class IndexedPicturesTest(unittest.TestCase):
    def test_image_view_file_urls_stay_inside_the_owning_checkout(self):
        with tempfile.TemporaryDirectory() as d:
            folder = Path(d).resolve()
            img = folder / 'small #1.png'
            img.touch()
            def pictures(path):
                event = dict(type='event_msg', payload=dict(type='item_completed',
                             item=dict(type='ImageView', path=path)))
                return P.entries(event, folder, 't1', 'sample')
            for uri in (img.as_uri(), img.as_uri().replace('file:///', 'file://localhost/')):
                self.assertEqual(pictures(uri), [P.Picture(img.name, img)])
            encoded = folder / 'version%20#1.png'
            encoded.touch()
            record = dict(type='event_msg', payload=dict(type='agent_message',
                          message=f'![Proof]({encoded.as_uri()})'))
            self.assertEqual(P.entries(record, folder), [P.Picture(encoded.name, encoded)])
            (folder / 'link.png').symlink_to(img)
            for uri in (img.as_uri().replace('file:///', 'file://other/'), 'file:relative.png',
                        (folder/'link.png').as_uri(), img.as_uri()+'?token=x',
                        folder.as_uri()+'/%2e%2e/'+folder.name+'/small%20%231.png',
                        'file:////server/file.png', 'file:///tmp/invalid%00.png'):
                self.assertEqual(pictures(uri), [], uri)

    def test_collapsed_images_follow_their_reply_across_incremental_reads(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as d:
            folder = Path(d).resolve()
            history = folder / 'chat.jsonl'
            history.touch()
            def append(kind, **data):
                item = dict(type=kind, **data)
                with history.open('a') as out:
                    out.write(json.dumps(dict(type='event_msg', payload=dict(type='item_completed',item=item)))+'\n')
            def view(n):
                img = folder / n / 'result.png'
                img.parent.mkdir()
                img.write_bytes(base64.b64decode(PNG))
                append('ImageView', path=img.as_uri())
                return img
            text = 'All 47 **unit tests** passed. I checked the English screenshots.'
            key = 'reply:' + hashlib.sha256(b'All47unittestspassedIcheckedtheE').hexdigest()
            def lookup():
                return P.indexed_pictures(folder, 't1', 'sample', history, [key, 'name:result.png'])
            with patch.object(P.repo_reboot, 'STATE', folder / 'state'):
                a = view('en')
                self.assertEqual(lookup()['items'][0]['key'], 'name:result.png')
                b = view('fr')
                append('AgentMessage', content=[dict(type='Text', text=text)])
                result = lookup()
                self.assertEqual([it['key'] for it in result['items']], [key, key])
                self.assertEqual([P.get_item(history, folder, it['ref']) for it in result['items']], [a,b])
                append('AgentMessage', content=[dict(type='Text', text=text)])
                self.assertEqual(lookup()['items'], [])
                view('next')
                append('UserMessage', content=[dict(type='text', text='Another turn')])
                append('AgentMessage', content=[dict(type='Text', text='Another response without any attached images.')])
                other = P.reply_key(dict(content=[dict(text='Another response without any attached images.')]))
                self.assertEqual(P.indexed_pictures(folder,'t1','sample',history,[other])['items'], [])

    @unittest.skipUnless(sys.platform == 'darwin','macOS temp path aliases')
    def test_wire_paste_and_local_mirror_resolve_to_a_single_original(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory(dir='/private/tmp') as d:
            folder=Path(d); image=folder/'photo.png'; image.write_bytes(base64.b64decode(PNG))
            alias=str(image).removeprefix('/private')
            parts=[dict(type='input_text',text=f'<image name=[Image #1] path="{alias}">'),
                   dict(type='input_image',image_url=URI),dict(type='input_text',text='</image>'),
                   dict(type='input_text',text='Look')]
            wire=dict(type='response_item',payload=dict(type='message',role='user',content=parts))
            mirror=dict(type='event_msg',payload=dict(type='user_message',message='Look',local_images=[str(image)]))
            log=folder/'sample.jsonl'
            log.write_text(json.dumps(wire)+'\n'+json.dumps(mirror)+'\n')
            key='user:'+hashlib.sha256(b'Look').hexdigest()+':1'
            with patch.object(P.repo_reboot,'STATE',folder/'state'):
                result=P.indexed_pictures(folder,'t1','sample',log,[key])
                self.assertEqual([item['ref'] for item in result['items']],['0-0'])

    def test_history_distinguishes_reused_markers_and_reads_partial_appends(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            history=root/'history.jsonl'
            def record(text, uri):
                parts=[dict(type='input_text',text='<image name=[Image #1] path="/gone/picture.png">'),
                       dict(type='input_image',image_url=uri),dict(type='input_text',text='</image>'),
                       dict(type='input_text',text=text)]
                return json.dumps(dict(type='response_item',payload=dict(type='message',role='user',content=parts)))
            def key(text):
                return 'user:'+hashlib.sha256(''.join(text.split())[:48].encode()).hexdigest()+':1'
            first,second=key('First paste'),key('Second paste')
            history.write_text(record('First paste',URI)+'\n'+record('Second paste',URI))
            with patch.object(P.repo_reboot,'STATE',root/'state'):
                lookup=lambda: P.indexed_pictures(root,'t1','sample',history,[first,second])
                self.assertEqual([i['key'] for i in lookup()['items']],[first])
                with history.open('a') as f:f.write('\n')
                result=lookup()
                self.assertEqual([i['key'] for i in result['items']],[first,second])
                ref=result['items'][0]['ref']
                self.assertEqual(P.get_item(history,root,ref,'t1','sample'),URI)
                self.assertEqual(result['assets'][ref]['original'],hashlib.sha256(base64.b64decode(PNG)).hexdigest())
                with history.open('a') as f:f.write(record('First paste',URI).replace('/gone/picture.png','/gone/other.png')+'\n')
                self.assertEqual([i['key'] for i in lookup()['items']],[second])

    def test_saved_generated_picture_and_assistant_link_match_exact_file(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as d:
            folder=Path(d);img=folder/'output.png';img.write_bytes(base64.b64decode(PNG))
            chat=folder/'chat.jsonl'
            reply = dict(type='AgentMessage', content=[dict(type='Text', text='Here is the finished illustration for the new screen.')])
            events = [dict(type='image_generation_end',saved_path=str(img)),
                      dict(type='item_completed',item=dict(type='ImageGeneration', savedPath=img.as_uri())),
                      dict(type='item_completed',item=reply)]
            chat.write_text(''.join(json.dumps(dict(type='event_msg',payload=event))+'\n' for event in events))
            with patch.object(P.repo_reboot,'STATE',folder/'state'):
                result=P.indexed_pictures(folder,'t1','sample',chat,['path:output.png','name:output.png','path:elsewhere.png'])
                self.assertEqual([i['key'] for i in result['items']],['path:output.png','name:output.png'])
                self.assertEqual(len(result['assets']),1)
                folded=P.indexed_pictures(folder,'t1','sample',chat,[P.reply_key(reply)])
                self.assertEqual(len(folded['items']),1)
                self.assertEqual(P.get_item(chat,folder,folded['items'][0]['ref']),img)
                args=['lookup','t1',json.dumps([P.reply_key(reply)])]
                with patch.object(P,'root',return_value=folder),patch.object(P,'live_history',return_value=('sample',chat)),patch.object(P,'preview',wraps=P.preview) as render:
                    P.main(args)
                    self.assertEqual(render.call_args.args[1],'thumb')
                    P.main(args+['inline'])
                    self.assertEqual(render.call_args.args[1],'inline')
                    with self.assertRaises(ValueError):
                        P.main(args+['original'])
