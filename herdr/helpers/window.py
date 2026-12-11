#!/usr/bin/env python3
"""Open an independent Herdr window on the same core; never launch an agent."""
import argparse,copy,ctypes,fcntl,hashlib,json,os,re,shutil,socket,subprocess as sp,sys,time
from pathlib import Path
from urllib.parse import quote

def load(path,default=None):
 try:return json.loads(path.read_text())
 except FileNotFoundError:return default

def save(path,data):
 path.parent.mkdir(parents=True,exist_ok=True)
 path.write_text(json.dumps(data,indent=2)+'\n');path.chmod(0o600)

def find(node,key):
 if node.get('id')==key:return node
 for child in node.get('children',[]):
  found=find(child,key)
  if found:return found
 return None

def sync_interface(origin,destination):
 # Herdr's asset loader requires real files beneath each app home.
 # Refresh only our managed interface files; preserve this window's layout,
 # state, settings, focus and position.
 for folder in ['helpers']+['mods/'+p.name for p in (origin/'mods').iterdir() if p.name.startswith('repo-') and p.is_dir()]:
  src=origin/folder;target=destination/folder
  if not src.is_dir():continue
  if target.is_symlink():
   if target.resolve()!=src.resolve():raise RuntimeError('Unexpected window interface link: '+str(target))
   target.unlink()
  for item in src.rglob('*'):
   if not item.is_file() or '__pycache__' in item.parts:continue
   out=target/item.relative_to(src)
   if out.is_file() and out.read_bytes()==item.read_bytes():continue
   out.parent.mkdir(parents=True,exist_ok=True)
   shutil.copy2(item,out)

def prepare(source,lane,context=None):
 shared=load(source/'shared.json',{})
 context=context or shared.get('repo.portrait.lanes',{}).get(lane)
 if not isinstance(context,dict) or not context.get('cwd') or not context.get('stream'):
  raise RuntimeError('Choose a stream before opening another window.')
 if not context['cwd'].startswith('/') or not re.fullmatch(r'[a-z0-9]+(?:-[a-z0-9]+)*',context['stream']) or context.get('role') not in ('studio','work'):
  raise RuntimeError('Invalid stream context for the new window.')
 origin=Path((load(source/'repo-window.json',{}) or {}).get('origin',str(source))).resolve()
 identity=[context.get('on'),context['cwd'],context.get('role')]
 if context.get('exactTerminal'):identity.append(context.get('terminal'))
 key=hashlib.sha256(json.dumps(identity).encode()).hexdigest()[:12]
 slug=re.sub('[^a-z0-9-]+','-',(context.get('repo','stream')+'-'+context['stream']).lower()).strip('-')[:48]
 legacy=origin/'screens'/(slug+'-'+key)
 # macOS Unix sockets cannot use long profile paths. Keep existing short profiles.
 destination=legacy if legacy.exists() and len(os.fsencode(str(legacy/'herdr-app.sock')))<104 else origin/'screens'/('w-'+key)
 if len(os.fsencode(str(destination/'herdr-app.sock')))>=104:
  raise RuntimeError('Herdr profile path is too long for its control socket; move the app home to a shorter path. No window was launched.')
 if destination==source:raise RuntimeError('This stream already has its own window. Switch to the other Herdr window to open a different stream.')
 destination.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
 with (destination.parent/(key+'.lock')).open('a') as lock:
  fcntl.flock(lock,fcntl.LOCK_EX)
  if destination.exists():
   record=load(destination/'repo-window.json',{})
   if record.get('key')!=key or record.get('origin')!=str(origin):raise RuntimeError('Existing window profile is not managed by Studio / Work.')
   sync_interface(origin,destination)
   return destination,context
  layout_name=shared.get('layout','studio-work-portrait')
  if Path(layout_name).name!=layout_name:raise RuntimeError('Invalid source layout name.')
  tree=load(source/'layouts'/(layout_name+'.json'))
  if not isinstance(tree,dict):raise RuntimeError('Source window layout is unavailable.')
  selected=find(tree,lane+'-lane');streams=find(tree,'portrait-streams');manager=find(tree,'portrait-bar')
  if not selected or not streams or not manager:raise RuntimeError('Choose a stream from the Studio / Work layout.')
  selected=copy.deepcopy(selected);selected['size']={'weight':1};selected['min']=300
  find(selected,lane+'-conversation')['content']=({'terminal':context['terminal']} if context.get('terminal') else {'mod':'repo-portrait','props':{'kind':'empty','lane':lane}})
  find(selected,lane+'-views')['hidden']=True;find(selected,lane+'-info')['hidden']=True
  streams['children']=[selected];streams['type']='column'
  manager['content']['props']['defaults']={lane:context}
  manager['content']['props']['windowTitle']=context.get('repo','Repository')+' / '+context['stream']
  tree.pop('preview',None)
  sidebar=find(tree,'sidebar')
  if sidebar:sidebar['hidden']=True
  destination.mkdir(mode=0o700)
  sync_interface(origin,destination)
  for name in ('settings.json','keys.json','update-notes.json'):
   if (origin/name).is_file():shutil.copy2(origin/name,destination/name)
  save(destination/'layouts/studio-work-window.json',tree)
  save(destination/'shared.json',{'layout':'studio-work-window','frame.welcomed':'finished',
      'repo.portrait.lanes':{lane:context},'repo.portrait.views':{lane:None},
      'repo.portrait.info':{lane:None},'space.colors':shared.get('space.colors',{})})
  save(destination/'window.json',{'state':'windowed','bounds':[80,80,1280,900]})
  save(destination/'repo-window.json',{'version':1,'key':key,'origin':str(origin),'stream':context['stream']})
 return destination,context

def focus_context(executable,env,context):
 terminal=context.get('terminal')
 if not terminal:return
 # The layout binds the terminal directly; labels are not native tab IDs.
 sp.run([executable,'do','pane.focus',json.dumps({'terminal':terminal})],env=env,capture_output=True,text=True,timeout=3)

def open_window(source,lane,context=None):
 destination,context=prepare(source,lane,context)
 with (destination/'open.lock').open('a') as lock:
  fcntl.flock(lock,fcntl.LOCK_EX)
  return launch_window(destination,context)

def launch_window(destination,context):
 executable=os.environ.get('BOLLARD_HERDR_DESKTOP') or shutil.which('herdr-app')
 if not executable:raise RuntimeError('The Herdr desktop launcher is unavailable on this computer.')
 env=dict(os.environ,HERDR_APP_HOME=str(destination))
 # Reuse an existing display. An unacknowledged live launch must not be replayed.
 try:
  current=sp.run([executable,'status'],env=env,capture_output=True,text=True,timeout=2)
  if current.returncode==0:
   focus_context(executable,env,context)
   return {'opened':True,'home':str(destination),'stream':context['stream'],'message':'Reused the existing stream window.'}
 except sp.TimeoutExpired:pass
 previous=load(destination/'launch-process.json',{})
 if previous.get('pid'):
  try:os.kill(previous['pid'],0)
  except ProcessLookupError:pass
  else:raise RuntimeError('This window is already opening or is unresponsive. Inspect it before retrying; no duplicate was launched.')
 with (destination/'launch.log').open('w') as log:
  os.chmod(log.name,0o600)
  proc=sp.Popen([executable],env=env,stdin=sp.DEVNULL,stdout=log,stderr=log,start_new_session=True)
 save(destination/'launch-process.json',{'pid':proc.pid})
 deadline=time.monotonic()+18
 while time.monotonic()<deadline:
  try:
   r=sp.run([executable,'status'],env=env,capture_output=True,text=True,timeout=2)
   if r.returncode==0:
    status=json.loads(r.stdout)
    if status.get('errors'):raise RuntimeError('The new window reported a layout error. See '+str(destination/'launch.log'))
    focus_context(executable,env,context)
    return {'opened':True,'home':str(destination),'stream':context['stream'],
            'message':'Opened '+context.get('repo','Repository')+' / '+context['stream']+'. Move it to any screen; Herdr remembers its position.'}
  except (sp.TimeoutExpired,json.JSONDecodeError):pass
  if proc.poll() not in (None,0):raise RuntimeError('Herdr could not open the window. See '+str(destination/'launch.log'))
  time.sleep(.3)
 raise RuntimeError('Herdr is still opening. Click the window again shortly; its profile is preserved.')

def agent_windows(source, context):
 origin=Path((load(source/'repo-window.json',{}) or {}).get('origin',str(source))).resolve()
 profiles=[origin]+sorted((origin/'screens').glob('*'))
 matches=[]
 for home in profiles:
  if not home.is_dir():continue
  if home!=origin:
   owner=(load(home/'repo-window.json',{}) or {}).get('origin')
   if not owner or Path(owner).resolve()!=origin:continue
  if not (home/'herdr-app.sock').is_socket():continue
  state=load(home/'shared.json',{}) or {}
  for lane,c in state.get('repo.portrait.displayed',state.get('repo.portrait.lanes',{})).items():
   exact=c.get('terminal')==context.get('terminal')
   parent=c.get('terminal')==context.get('parent') and bool(context.get('parent'))
   # Child requests live in the parent's Questions tool, not a new stream.
   if parent:matches.append((0,home,lane,False))
   elif exact:matches.append((1,home,lane,True))
 return sorted(matches,key=lambda x:(x[0],str(x[1])))


def activate_window(home):
 if sys.platform!='darwin':raise RuntimeError('Automatic window activation currently requires macOS.')
 # Find the process serving this exact profile, not every Herdr application.
 result=sp.run(['/usr/sbin/lsof','-t','-a','-U',str(home/'herdr-app.sock')],capture_output=True,text=True,timeout=3)
 pids=list(dict.fromkeys(x for x in result.stdout.split() if x.isdigit()))
 if len(pids)!=1:raise RuntimeError('Could not identify the window process; no other window was activated.')
 raise_process(int(pids[0]))


def raise_process(pid):
 # NSRunningApplication.activate can return true without bringing independently
 # launched Herdr instances forward. Target the process serial number instead.
 class ProcessSerialNumber(ctypes.Structure):
  _fields_=[('high',ctypes.c_uint32),('low',ctypes.c_uint32)]
 services=ctypes.CDLL('/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices')
 services.GetProcessForPID.argtypes=[ctypes.c_int32,ctypes.POINTER(ProcessSerialNumber)]
 services.GetProcessForPID.restype=ctypes.c_int32
 services.SetFrontProcessWithOptions.argtypes=[ctypes.POINTER(ProcessSerialNumber),ctypes.c_uint32]
 services.SetFrontProcessWithOptions.restype=ctypes.c_int32
 serial=ProcessSerialNumber()
 if services.GetProcessForPID(pid,ctypes.byref(serial))!=0:
  raise RuntimeError('The Herdr window process is no longer available.')
 if services.SetFrontProcessWithOptions(ctypes.byref(serial),1)!=0:
  raise RuntimeError('macOS could not bring this Herdr instance forward.')
 # Verify the visible result, not just the activation API's return value.
 script='ObjC.import("AppKit"); function run(args) { for (var i=0;i<10;i++) { if (Number($.NSWorkspace.sharedWorkspace.frontmostApplication.processIdentifier)===Number(args[0])) return "focused"; delay(0.1); } throw Error("The requested Herdr window did not come to the front. Please select it from the Dock."); }'
 result=sp.run(['/usr/bin/osascript','-l','JavaScript','-e',script,str(pid)],capture_output=True,text=True,timeout=4)
 if result.returncode or result.stdout.strip()!='focused':
  raise RuntimeError(result.stderr.strip() or 'Could not verify the Herdr window came to the front.')



def focus_agent(source,context):
 terminal=context.get('terminal')
 if not isinstance(terminal,str) or not terminal:raise RuntimeError('Choose an agent to show.')
 executable=os.environ.get('BOLLARD_HERDR_DESKTOP') or shutil.which('herdr-app')
 if not executable:raise RuntimeError('Herdr desktop launcher is unavailable.')
 for _,home,lane,exact in agent_windows(source,context):
  env=dict(os.environ,HERDR_APP_HOME=str(home))
  try:
   status=sp.run([executable,'status'],env=env,capture_output=True,text=True,timeout=2)
   if status.returncode:continue
  except sp.TimeoutExpired:continue
  # Let the destination's own manager update its shared tool selection too.
  payload=quote(json.dumps({'lane':lane,'terminal':terminal,'exact':exact}),safe='')
  command='repo-portrait.attention-focus:' if exact else 'repo-portrait.question-open:'
  result=sp.run([executable,'do',command+payload],env=env,capture_output=True,text=True,timeout=3)
  if result.returncode:raise RuntimeError(result.stderr or result.stdout or 'Could not focus the agent.')
  activate_window(home)
  return {'found':True,'home':str(home),'terminal':terminal}
 return {'found':False,'terminal':terminal}


def list_windows(source):
 origin=Path((load(source/'repo-window.json',{}) or {}).get('origin',str(source))).resolve()
 result=[]
 executable=os.environ.get('BOLLARD_HERDR_DESKTOP') or shutil.which('herdr-app')
 if not executable:raise RuntimeError('Herdr desktop launcher is unavailable.')
 for home in [origin,*sorted((origin/'screens').glob('*'))]:
  if home==source or not home.is_dir() or not (home/'herdr-app.sock').is_socket():continue
  if home!=origin and (load(home/'repo-window.json',{}) or {}).get('origin')!=str(origin):continue
  try:
   status=sp.run([executable,'status'],env=dict(os.environ,HERDR_APP_HOME=str(home)),capture_output=True,text=True,timeout=2)
   if status.returncode:continue
  except sp.TimeoutExpired:continue
  state=load(home/'shared.json',{})
  rows=[{'id':key,'label':(c.get('repo') or 'Repository')+' / '+(c.get('stream') or 'Empty')} for key,c in state.get('repo.portrait.lanes',{}).items() if c]
  if rows:result.append({'home':str(home),'title':' · '.join(r['label'] for r in rows),'lanes':rows})
 return result

def move_view(source,lane,packet):
 if packet.get('lane')!=lane or not re.fullmatch(r'[a-z0-9]+',packet.get('id','')):raise RuntimeError('Invalid move request.')
 context=packet.get('state',{}).get('repo.portrait.lanes')
 if not context:raise RuntimeError('Source stream is unavailable.')
 if packet.get('destination')=='new':
  destination,context=prepare(source,lane,context)
  launch_window(destination,context)
  state=load(destination/'shared.json',{})
  candidates=[k for k,c in state.get('repo.portrait.lanes',{}).items() if c.get('terminal')==packet.get('terminal')]
  if len(candidates)!=1:raise RuntimeError('Destination has changed; original view preserved.')
  packet=dict(packet,replace=candidates[0])
 else:
  windows=list_windows(source)
  match=next((w for w in windows if w['home']==packet.get('destination')),None)
  if not match:raise RuntimeError('Destination window is closed; original view preserved.')
  if packet.get('placement',{}).get('target') not in [r['id'] for r in match['lanes']]:raise RuntimeError('Destination stream has changed; original view preserved.')
  destination=Path(match['home'])
 executable=os.environ.get('BOLLARD_HERDR_DESKTOP') or shutil.which('herdr-app')
 env=dict(os.environ,HERDR_APP_HOME=str(destination))
 command='repo-portrait.receive-move:'+quote(json.dumps(packet),safe='')
 sent=sp.run([executable,'do',command],env=env,capture_output=True,text=True,timeout=5)
 if sent.returncode:raise RuntimeError(sent.stderr or sent.stdout or 'Could not open destination; original preserved.')
 deadline=time.monotonic()+10
 while time.monotonic()<deadline:
  state=load(destination/'shared.json',{})
  ack=state.get('repo.portrait.move-result',{})
  if ack.get('id')==packet['id']:
   if ack.get('error'):raise RuntimeError(ack['error'])
   layout_name=state.get('layout','')
   if Path(layout_name).name!=layout_name:raise RuntimeError('Invalid destination layout.')
   tree=load(destination/'layouts'/(layout_name+'.json'),{})
   node=find(tree,ack['lane']+'-conversation')
   if node and node.get('content',{}).get('terminal')==packet.get('terminal'):
    return {'moved':True,'home':str(destination),'lane':ack['lane']}
  time.sleep(.1)
 raise RuntimeError('Destination did not confirm the conversation. Original view preserved; check the destination before retrying.')


# This bridge shares only view membership through the existing core subscription.
# A terminal label includes its creation time so an address cannot be recycled.
DESKTOP_MARK = 'bollard.desktop-open'
MOBILE_REQUEST = 'bollard.mobile-open'
DESKTOP_POSITION = 'bollard.desktop-position'

def window_alive(home):
 try:
  with socket.socket(socket.AF_UNIX) as client:
   client.settimeout(.3)
   client.connect(str(home/'herdr-app.sock'))
  return True
 except OSError:return False

def lane_positions(home,shared):
 # Use the layout tree's visual order. A top-level split stays together when
 # several nested desktop lanes have to share one mobile accordion.
 displayed=shared.get('repo.portrait.displayed') or {}
 name=shared.get('layout','')
 tree=load(home/'layouts'/(name+'.json'),{}) if name and Path(name).name==name else {}
 root=find(tree or {},'portrait-streams') or {}
 positions={}
 def visit(node,section):
  ident=node.get('id','')
  if ident.endswith('-lane') and ident[:-5] in displayed:
   positions[ident[:-5]]=section
   return
  for child in node.get('children',[]):visit(child,section)
 # Desktop can wrap a split in a single child after moving/removing a lane.
 # Descend to the first actual split before assigning its child groups.
 while len(root.get('children',[]))==1 and not root.get('id','').endswith('-lane'):
  root=root['children'][0]
 if root.get('id','').endswith('-lane'):visit(root,0)
 else:
  for index,node in enumerate(root.get('children',[])):visit(node,index)
 for lane in displayed:
  if lane not in positions:positions[lane]=len(positions)
 return positions

def stream_views(origin):
 views={}
 window=0
 for home in [origin,*sorted((origin/'screens').glob('*'))]:
  if not home.is_dir() or home.is_symlink():continue
  if home!=origin and (load(home/'repo-window.json',{}) or {}).get('origin')!=str(origin):continue
  if not window_alive(home):continue
  shared=load(home/'shared.json',{}) or {}
  displayed=shared.get('repo.portrait.displayed') or {}
  count=0
  for lane,section in lane_positions(home,shared).items():
   c=displayed[lane]
   if not isinstance(c,dict):continue
   a=c.get('terminal')
   if valid_address(a) and c.get('role') in ('studio','work') and c.get('cwd') and c.get('stream'):
    if a not in views:
     views[a]=[c['cwd'],c['stream'],c['role'],c.get('created'),[window,section,count]]
     count+=1
  if count:window+=1
 return views

def valid_address(a):
 return isinstance(a,str) and bool(re.fullmatch(r'(?:[\w.@:-]+/)?t[0-9a-z]+',a))

def core(*args):
 command=shutil.which('hc') or str(Path.home()/'.local/bin/hc')
 result=sp.run([command,'--json',*args],capture_output=True,text=True,timeout=10)
 if result.returncode:
  try:error=json.loads(result.stdout or result.stderr).get('error',{})
  except ValueError:error={}
  if args[0]=='get' and error.get('kind')=='not_found':return {}
  raise RuntimeError('Could not reach the workstream host.')
 return json.loads(result.stdout) if args[0]=='get' else None

def stream_identity(row):
 labels=row.get('labels') or {}
 if row.get('state')=='live' and not row.get('parent') and type(row.get('created_ms')) is int:
  return [labels.get('repo-tools.checkout'),labels.get('repo-tools.stream'),labels.get('repo-tools.role')]

def sync_desktop(source,action,request):
 origin=Path((load(source/'repo-window.json',{}) or {}).get('origin',str(source))).resolve()
 path=origin/'bollard-mobile-views.json'
 with (origin/'bollard-mobile-views.lock').open('a') as guard:
  fcntl.flock(guard,fcntl.LOCK_EX)
  views=stream_views(origin)
  state=load(path,{}) or {}
  original=copy.deepcopy(state)
  pending=False
  known=state.setdefault('published',{})
  if action=='publish-views':
   # Only contact a terminal when it enters/leaves the union of live windows.
   for address in sorted(set(known)|set(views)):
    if address in views and known.get(address,{}).get('view')==views[address]:continue
    try:
     row=core('get',address)
     stamp=str(row.get('created_ms'))
     labels=row.get('labels') or {}
     if address in views and stream_identity(row)==views[address][:3] and (views[address][3] is None or views[address][3]==row.get('created_ms')):
      args=[DESKTOP_MARK+'='+stamp,DESKTOP_POSITION+'='+':'.join(map(str,[stamp,*views[address][4]]))]
      if labels.get(MOBILE_REQUEST):args.append(MOBILE_REQUEST+'=')
      core('label',address,*args)
      known[address]=dict(view=views[address],created=stamp)
     elif address in known:
      if labels.get(DESKTOP_MARK)==known[address]['created']==stamp:core('label',address,DESKTOP_MARK+'=',DESKTOP_POSITION+'=')
      del known[address]
    except (TimeoutError,sp.TimeoutExpired,RuntimeError,OSError):
     # Keep this entry unchanged so the next refresh retries the failed host.
     pending=True
  else:
   address,token=request.get('address'),request.get('token','')
   if not valid_address(address) or not re.fullmatch(r'[0-9]+:[a-fA-F0-9-]{36}',token):
    raise ValueError('Invalid placement request.')
   row=core('get',address); labels=row.get('labels') or {}; identity=stream_identity(row)
   if (not identity or not all(identity) or identity[2] not in ('studio','work') or
       labels.get(MOBILE_REQUEST)!=token or str(row.get('created_ms'))!=token.split(':')[0]):
    raise ValueError('The placement request has changed. Check the stream again.')
   if action=='claim-view' and (views.get(address) or [])[:3]!=identity:
    claim=state.get('claim',{}).get(address,{})
    if claim.get('token')==token and time.time()-claim.get('at',0)<30:
     raise ValueError('This request is already being placed in another window.')
    state.setdefault('claim',{})[address]=dict(at=time.time(),token=token)
   else:
    core('label',address,MOBILE_REQUEST+'=')
    return {'place':False}
  state['claim']={k:v for k,v in state.get('claim',{}).items() if time.time()-v['at']<30}
  if state!=original:
   temp=path.with_suffix('.tmp');save(temp,state);temp.replace(path)
  if pending:raise RuntimeError('Some workstream hosts could not be synced. Desktop will retry.')
  return {'place':action=='claim-view'}


def main():
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('action',choices=['open','focus-agent','list-windows','move-view','publish-views','claim-view','dismiss-view']);p.add_argument('--source',type=Path,required=True);p.add_argument('--lane');p.add_argument('--context',type=json.loads);a=p.parse_args()
 if a.action=='open' and not a.lane:p.error('--lane is required for open')
 source=a.source.resolve()
 if a.action in ('publish-views','claim-view','dismiss-view'):result=sync_desktop(source,a.action,a.context or {})
 elif a.action=='list-windows':result=list_windows(source)
 elif a.action=='move-view':result=move_view(source,a.lane,a.context or {})
 elif a.action=='focus-agent':result=focus_agent(source,a.context or {})
 else:result=open_window(source,a.lane,a.context)
 print(json.dumps(result))
if __name__=='__main__':
 os.umask(0o077)
 try:main()
 except (OSError,ValueError,RuntimeError,sp.SubprocessError) as e:sys.exit('Herdr window: '+str(e))
