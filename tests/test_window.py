"""Window lifecycle tests never launch a real app or agent."""
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch, Mock
import window_helper as W

class Windows(unittest.TestCase):
    def test_mobile_membership_unions_live_windows_and_never_sends_input(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d).resolve(); child=root/'screens/second'; dead=root/'screens/closed'
            context=dict(terminal='box/t1',cwd='/one',stream='sample',role='work')
            for home in (root,child,dead):
                W.save(home/'shared.json',{'repo.portrait.displayed':{'top':dict(context,terminal='box/t2') if home==dead else context}})
                if home!=root:W.save(home/'repo-window.json',{'origin':str(root)})
            (root/'screens'/'second.lock').touch()
            labels={'repo-tools.checkout':'/one','repo-tools.stream':'sample','repo-tools.role':'work'}
            row={'address':'box/t1','state':'live','created_ms':12,'labels':labels}
            def core(cmd,address,*args):
                self.assertEqual(address,'box/t1')
                if cmd=='get':return row
                self.assertEqual(cmd,'label')
                for change in args:
                    key,val=change.split('=',1)
                    if val:labels[key]=val
                    else:labels.pop(key,None)
            with patch.object(W,'window_alive',side_effect=lambda p:p!=dead),patch.object(W,'core',side_effect=core) as api:
                W.sync_desktop(root,'publish-views',{})
                self.assertEqual(labels[W.DESKTOP_MARK],'12')
                self.assertEqual(labels[W.DESKTOP_POSITION],'12:0:0:0')
                W.save(root/'shared.json',{'repo.portrait.displayed':{}})
                count=api.call_count
                W.sync_desktop(child,'publish-views',{})
                self.assertEqual(api.call_count,count)
                W.save(child/'shared.json',{'repo.portrait.displayed':{}})
                W.sync_desktop(root,'publish-views',{})
                self.assertNotIn(W.DESKTOP_MARK,labels)
                self.assertEqual(api.call_count-count,2)

    def test_mobile_positions_use_window_and_nested_lane_order_once_per_stream(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); child=root/'screens/second'
            def lane(name):
                return {'id':name+'-lane'}
            for home,pairs in [(root,[('b','t2'),('c','t3'),('a','t1')]),(child,[('same','t1'),('d','t4')])]:
                W.save(home/'shared.json',{'layout':'demo','repo.portrait.displayed':{
                    key:dict(terminal=address,cwd='/repo',stream=key,role='work',created=1) for key,address in pairs}})
            W.save(child/'repo-window.json',{'origin':str(root)})
            W.save(root/'layouts/demo.json',{'id':'portrait-streams','children':[{'children':[
                {'children':[lane('a'),lane('b')]},lane('c')]}]})
            with patch.object(W,'window_alive',return_value=True):
                views=W.stream_views(root)
            self.assertEqual([(a,v[4]) for a,v in views.items()],[
                ('t1',[0,0,0]),('t2',[0,0,1]),('t3',[0,1,2]),('t4',[1,1,0])])

    def test_mobile_sync_keeps_progress_when_another_host_is_offline(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            view=['/demo','demo','studio',12,[0,0,0]]
            views={'a/t1':view,'z/t2':view}
            row={'state':'live','created_ms':12,'labels':{'repo-tools.role':'studio',
                 'repo-tools.stream':'demo','repo-tools.checkout':'/demo'}}
            def core(action,address,*args):
                if address=='a/t1':raise RuntimeError('host offline')
                if action=='get':return row
            with patch.object(W,'stream_views',return_value=views),patch.object(W,'core',side_effect=core) as api:
                with self.assertRaisesRegex(RuntimeError,'will retry'):W.sync_desktop(root,'publish-views',{})
                self.assertEqual(set(W.load(root/'bollard-mobile-views.json')['published']),{'z/t2'})
                api.reset_mock();api.side_effect=None;api.return_value=row
                W.sync_desktop(root,'publish-views',{})
                self.assertEqual([c.args[1] for c in api.call_args_list],['a/t1','a/t1'])
                self.assertEqual(set(W.load(root/'bollard-mobile-views.json')['published']),set(views))

    def test_mobile_placement_checks_live_incarnation_and_serializes_window_choices(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); token='12:4a54a93b-9cd4-46d3-88d7-d0021b9494ac'
            req={'address':'box/t1','token':token}
            row={'state':'live','created_ms':12,'labels':{'repo-tools.role':'studio',
                 'repo-tools.stream':'sample','repo-tools.checkout':'/demo',W.MOBILE_REQUEST:token}}
            with patch.object(W,'stream_views',return_value={}) as views,patch.object(W,'core',return_value=row) as api:
                self.assertTrue(W.sync_desktop(root,'claim-view',req)['place'])
                with self.assertRaisesRegex(ValueError,'another window'):W.sync_desktop(root,'claim-view',req)
                row['created_ms']=13
                with self.assertRaisesRegex(ValueError,'changed'):W.sync_desktop(root,'dismiss-view',req)
                row['created_ms']=12
                views.return_value={'box/t1':['/demo','sample','studio']}
                self.assertFalse(W.sync_desktop(root,'claim-view',req)['place'])
                self.assertEqual(api.call_args.args,('label','box/t1',W.MOBILE_REQUEST+'='))
                self.assertFalse(W.sync_desktop(root,'dismiss-view',req)['place'])

    def test_long_stream_names_use_short_socket_safe_profile(self):
        with tempfile.TemporaryDirectory(dir='/tmp') as d:
            root=Path(d)
            (root/'mods').mkdir()
            (root/'layouts').mkdir()
            tree={'children':[{'id':'portrait-bar','content':{'props':{}}},
                {'id':'portrait-streams','children':[{'id':'top-lane','children':[
                    {'id':'top-conversation'},{'id':'top-views'},{'id':'top-info'}]}]}]}
            W.save(root/'layouts/studio-work-portrait.json',tree)
            context=dict(cwd='/repo/worktrees/example',stream='example-'+'long-'*20+'stream',role='work',repo='long-repository-name',terminal='t1')
            destination,_=W.prepare(root,'top',context)
            self.assertTrue(destination.name.startswith('w-'))
            self.assertLess(len(os.fsencode(str(destination/'herdr-app.sock'))),104)
            self.assertEqual(W.prepare(root,'top',context)[0],destination)

    def test_existing_window_is_reused_without_spawning(self):
        with tempfile.TemporaryDirectory() as d, patch.object(W.shutil,'which',return_value='/fake/herdr'), patch.object(W.sp,'run',return_value=SimpleNamespace(returncode=0)), patch.object(W,'focus_context'), patch.object(W.sp,'Popen') as spawn:
            self.assertTrue(W.launch_window(Path(d),{'stream':'demo'})['opened'])
            spawn.assert_not_called()

    def test_live_unacknowledged_window_is_not_replayed(self):
        with tempfile.TemporaryDirectory() as d, patch.object(W.shutil,'which',return_value='/fake/herdr'), patch.object(W.sp,'run',return_value=SimpleNamespace(returncode=1)), patch.object(W.os,'kill'), patch.object(W.sp,'Popen') as spawn:
            W.save(Path(d)/'launch-process.json',{'pid':123})
            with self.assertRaisesRegex(RuntimeError,'no duplicate'):
                W.launch_window(Path(d),{'stream':'demo'})
            spawn.assert_not_called()

    def test_focus_uses_terminal_not_stale_tab_labels(self):
        with patch.object(W.sp, 'run') as run:
            W.focus_context('/fake/herdr', {}, {'terminal': 'host/t1'})
            self.assertEqual(run.call_count, 1)
            args = run.call_args.args[0]
            self.assertEqual(args[1:3], ['do', 'pane.focus'])
            self.assertEqual(json.loads(args[3]), {'terminal': 'host/t1'})

    def test_attention_matches_exact_window_before_stream_and_ignores_unmanaged(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d).resolve();child=root/'screens/w-child';child.mkdir(parents=True)
            W.save(root/'shared.json',{'repo.portrait.lanes':{'top':dict(cwd='/repo',stream='demo',role='work',on='box',terminal='box/t1')}})
            W.save(child/'repo-window.json',dict(origin=str(root)))
            W.save(child/'shared.json',{'repo.portrait.lanes':{'bottom':dict(terminal='box/old')},'repo.portrait.displayed':{'bottom':dict(cwd='/repo',stream='demo',role='work',on='box',terminal='box/t2')}})
            (root/'screens/a.lock').touch()
            ctx=dict(cwd='/repo',stream='demo',role='work',on='box',terminal='box/t2')
            with patch.object(Path,'is_socket',return_value=True):
                matches=W.agent_windows(root,ctx)
            self.assertEqual(matches[0][1],child)
            self.assertTrue(matches[0][3])
            self.assertEqual(len(matches),1)

    def test_attention_focus_never_launches_window_or_agent(self):
        with tempfile.TemporaryDirectory() as d:
            home=Path(d)
            with patch.object(W,'agent_windows',return_value=[(0,home,'top',True)]),patch.object(W.shutil,'which',return_value='/fake/herdr'),patch.object(W.sp,'run',return_value=SimpleNamespace(returncode=0)) as run,patch.object(W,'activate_window') as activate,patch.object(W.sp,'Popen') as spawn:
                result=W.focus_agent(home,{'terminal':'box/t2'})
            self.assertTrue(result['found']);spawn.assert_not_called();activate.assert_called_once_with(home)
            self.assertIn('repo-portrait.attention-focus:',run.call_args.args[0][2])

    def test_attention_without_open_window_returns_fallback(self):
        with patch.object(W,'agent_windows',return_value=[]),patch.object(W.shutil,'which',return_value='/fake/herdr'),patch.object(W.sp,'Popen') as spawn:
            self.assertFalse(W.focus_agent(Path('/app'),{'terminal':'box/t2'})['found'])
            spawn.assert_not_called()

    def test_raise_process_targets_pid_and_verifies_foreground(self):
        service=Mock()
        service.GetProcessForPID.return_value=0
        service.SetFrontProcessWithOptions.return_value=0
        with patch.object(W.ctypes,'CDLL',return_value=service),patch.object(W.sp,'run',return_value=SimpleNamespace(returncode=0,stdout='focused\n')) as run:
            W.raise_process(12345)
        self.assertEqual(service.GetProcessForPID.call_args.args[0],12345)
        self.assertEqual(service.SetFrontProcessWithOptions.call_args.args[1],1)
        self.assertEqual(run.call_args.args[0][-1],'12345')

    def test_raise_process_rejects_false_activation_success(self):
        service=Mock()
        service.GetProcessForPID.return_value=0
        service.SetFrontProcessWithOptions.return_value=0
        with patch.object(W.ctypes,'CDLL',return_value=service),patch.object(W.sp,'run',return_value=SimpleNamespace(returncode=1,stdout='',stderr='Window stayed behind')):
            with self.assertRaisesRegex(RuntimeError,'Window stayed behind'):
                W.raise_process(12345)

    def test_move_requires_destination_ack_and_saved_terminal_before_success(self):
        with tempfile.TemporaryDirectory() as d:
            destination=Path(d)/'destination';destination.mkdir()
            W.save(destination/'shared.json',{'layout':'view','repo.portrait.move-result':{'id':'abc','lane':'moved-abc'}})
            W.save(destination/'layouts/view.json',{'id':'moved-abc-conversation','content':{'terminal':'box/t1'}})
            packet={'id':'abc','lane':'top','destination':str(destination),'terminal':'box/t1','state':{'repo.portrait.lanes':{'stream':'demo'}},'placement':{'target':'bottom'}}
            with patch.object(W,'list_windows',return_value=[{'home':str(destination),'lanes':[{'id':'bottom'}]}]),patch.object(W.shutil,'which',return_value='/fake/herdr'),patch.object(W.sp,'run',return_value=SimpleNamespace(returncode=0)) as run:
                result=W.move_view(Path(d),'top',packet)
            self.assertTrue(result['moved'])
            self.assertIn('receive-move:',run.call_args.args[0][2])
            self.assertEqual(run.call_count,1) # no agent restart or source removal

    def test_move_rejects_closed_window_before_sending(self):
        packet={'id':'abc','lane':'top','destination':'/closed','state':{'repo.portrait.lanes':{'stream':'demo'}}}
        with patch.object(W,'list_windows',return_value=[]),patch.object(W.sp,'run') as run:
            with self.assertRaisesRegex(RuntimeError,'closed'):
                W.move_view(Path('/source'),'top',packet)
            run.assert_not_called()

    def test_move_preserves_source_when_destination_rejects(self):
        with tempfile.TemporaryDirectory() as d:
            destination=Path(d)
            W.save(destination/'shared.json',{'repo.portrait.move-result':{'id':'abc','error':'Destination changed'}})
            packet={'id':'abc','lane':'top','destination':d,'state':{'repo.portrait.lanes':{'stream':'demo'}},'placement':{'target':'bottom'}}
            with patch.object(W,'list_windows',return_value=[{'home':d,'lanes':[{'id':'bottom'}]}]),patch.object(W.shutil,'which',return_value='/fake/herdr'),patch.object(W.sp,'run',return_value=SimpleNamespace(returncode=0)):
                with self.assertRaisesRegex(RuntimeError,'Destination changed'):
                    W.move_view(Path('/source'),'top',packet)

    def test_child_attention_prefers_parent_questions_without_new_window(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d).resolve();child=root/'screens/w-child';child.mkdir(parents=True)
            W.save(root/'shared.json',{'repo.portrait.displayed':{'top':{'terminal':'box/parent'}}})
            W.save(child/'repo-window.json',{'origin':str(root)})
            W.save(child/'shared.json',{'repo.portrait.displayed':{'top':{'terminal':'box/child'}}})
            with patch.object(Path,'is_socket',return_value=True):
                matches=W.agent_windows(root,{'terminal':'box/child','parent':'box/parent'})
            self.assertEqual(matches[0][1],root)
            self.assertFalse(matches[0][3])
            with patch.object(W,'agent_windows',return_value=matches[:1]),patch.object(W.shutil,'which',return_value='/fake/herdr'),patch.object(W.sp,'run',return_value=SimpleNamespace(returncode=0)) as run,patch.object(W,'activate_window'),patch.object(W.sp,'Popen') as spawn:
                result=W.focus_agent(root,{'terminal':'box/child','parent':'box/parent'})
            self.assertTrue(result['found'])
            self.assertIn('repo-portrait.question-open:',run.call_args.args[0][2])
            spawn.assert_not_called()


class RestoreWindows(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory(dir='/tmp')
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()
        self.context=dict(stream='demo',cwd='/demo',role='studio',terminal='host/t1')
        self.layout(self.root)
        (self.root/'herdr-app.sock').touch()
        self.live={self.root}
        for name in ('window_alive','launch_window','reveal','core'):
            mock=patch.object(W,name)
            setattr(self,name,mock.start())
            self.addCleanup(mock.stop)
        self.window_alive.side_effect=self.live.__contains__
        self.core.side_effect=AssertionError('Restoring windows must never touch agents')

    def layout(self,home):
        W.save(home/'layouts/test.json',{'children':[
            {'id':'portrait-bar','content':{'props':{'defaults':{'top':self.context}}}},
            {'id':'portrait-streams','children':[{'id':'top-lane'}]}]})
        W.save(home/'shared.json',{'layout':'test','repo.portrait.lanes':{'top':self.context},
                                   'repo.portrait.displayed':{'top':self.context}})

    def profile(self,n,**extra):
        key='%012x'%n
        home=self.root/'screens'/('w-'+key)
        self.layout(home)
        W.save(home/'repo-window.json',dict(version=1,key=key,origin=str(self.root),**extra))
        return home

    def test_upgrade_adopts_only_live_windows_and_restores_once_per_launch(self):
        old=self.profile(1)
        (old/'herdr-app.sock').touch()
        other=self.profile(2)
        self.live.add(other)
        W.save(other/'window.json',{'display':'monitor','bounds':[10,20,640,800]})
        before=[p.read_bytes() for p in (other/'window.json',other/'shared.json')]
        self.assertEqual(W.restore_windows(self.root,startup=True),dict(opened=0,reused=1,failed=[]))
        self.reveal.assert_called_once_with(other)
        self.assertTrue(W.load(other/'repo-window.json')['restore'])
        self.assertNotIn('restore',W.load(old/'repo-window.json'))
        self.live.remove(other)
        W.restore_windows(self.root,startup=True)  # manager hot reload
        W.restore_windows(other,startup=True)  # sibling startup
        self.launch_window.assert_not_called()
        (self.root/'herdr-app.sock').rename(self.root/'old.sock')
        (self.root/'herdr-app.sock').touch()
        self.assertEqual(W.restore_windows(self.root,startup=True)['opened'],1)
        self.launch_window.assert_called_once_with(other,self.context,restoring=True)
        self.assertEqual(before,[p.read_bytes() for p in (other/'window.json',other/'shared.json')])

    def test_reopen_from_sibling_reveals_main_and_reuses_hidden_windows(self):
        a,b=self.profile(1,restore=True),self.profile(2,restore=True)
        self.live.update((a,b))
        self.assertEqual(W.restore_windows(a),dict(opened=0,reused=2,failed=[]))
        self.assertEqual([c.args[0] for c in self.reveal.call_args_list],[self.root,b])
        self.launch_window.assert_not_called()

    def test_empty_or_moved_lanes_never_restore_from_old_defaults_or_display_cache(self):
        for i,pins in enumerate(({}, {'top':None}, {'removed':self.context})):
            home=self.profile(i,restore=True)
            state=W.load(home/'shared.json')
            state['repo.portrait.lanes']=pins
            W.save(home/'shared.json',state)
        self.assertEqual(W.restore_windows(self.root),dict(opened=0,reused=0,failed=[]))
        self.launch_window.assert_not_called()

    def test_rejects_foreign_profiles_and_isolates_one_broken_window(self):
        bad=self.profile(1,restore=True)
        (bad/'shared.json').write_text('{')
        good=self.profile(2,restore=True)
        foreign=self.profile(3,restore=True)
        W.save(foreign/'repo-window.json',dict(W.load(foreign/'repo-window.json'),origin='/other'))
        (self.root/'screens'/'link-000000000002').symlink_to(good)
        self.assertEqual(W.restore_windows(self.root),dict(opened=1,reused=0,failed=[bad.name]))
        self.launch_window.assert_called_once_with(good,self.context,restoring=True)

    def test_only_successful_user_opens_are_remembered(self):
        home=self.profile(1)
        self.launch_window.side_effect=RuntimeError('not available')
        with self.assertRaises(RuntimeError):W.open_profile(home,self.context)
        self.assertNotIn('restore',W.load(home/'repo-window.json'))
        self.launch_window.side_effect=None
        W.open_profile(home,self.context)
        self.assertTrue(W.load(home/'repo-window.json')['restore'])

    def test_pid_reuse_after_reboot_does_not_block_a_real_launch(self):
        home=self.profile(1,restore=True)
        W.save(home/'launch-process.json',dict(pid=234,started='old boot'))
        with patch.object(W.os,'kill'),patch.object(W,'process_start',return_value='new boot') as start:
            self.assertFalse(W.launch_pending(home))
            start.return_value='old boot'
            self.assertTrue(W.launch_pending(home))
