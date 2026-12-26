"""Guarded local sources and a user-mounted SMB destination."""
import os, sys, json, stat, time, hashlib, subprocess as sp, datetime as dt
import uuid, re, zipfile
from pathlib import Path as P
sys.path.insert(0,str(P(__file__).resolve().parent))
from routing import H,R,load_binding,make_resolver,mount_source,norm,checked_directory
os.umask(0o077)
identity=load_binding(R)
rootset=identity['roots']
resolve=make_resolver(identity['mapping'])
V=P(identity['mount'])
N=V/identity['destination']
M=N/'.project-sync'
deny=set()

secret=re.compile(rb'-----BEGIN (?:OPENSSH |RSA |EC |DSA |ENCRYPTED )?PRIVATE KEY-----|(?:(?<![a-zA-Z])sk-(?:proj-|ant-)?[A-Za-z0-9_\-]{29,}|gh[pousr]_[a-zA-Z0-9]{30,}|AKIA[A-Z0-9]{16}|AIza[a-zA-Z0-9_-]{34,}|xox[baprs]-[0-9a-zA-Z-]{25,})|(?:password|passwd|api[_-]?key|access[_-]?token|refresh[_-]?token|client[_-]?secret|\xe5\xaf\x86\xe7\xa0\x81|\xe5\x8f\xa3\xe4\xbb\xa4)["\x27 ]{0,3}[:=]["\x27 ]{0,4}[a-z0-9./+_@!~%\-#$]{8,}',re.I)
def now():
 return dt.datetime.now().astimezone().strftime('%Y-%m-%d %H:%M:%S')
def current():
 return time.monotonic()
def store(p,data):
 q=R/('.out-'+uuid.uuid4().hex)
 with q.open('xb') as f:
  f.write(data);f.flush();os.fsync(f.fileno())
 os.replace(q,p)
def save(p,data):
 store(p,json.dumps(data,ensure_ascii=True,separators=(',',':')).encode())
def event(what,**kw):
 with (R/'events.jsonl').open('a',encoding='utf-8') as f:
  print(json.dumps(dict(time=now(),event=what,**kw),ensure_ascii=True),file=f,flush=True)
class Stop(Exception):pass
def must(ok,why):
 if not ok:raise Stop(why)
def fp(st):return [st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns,st.st_ctime_ns]
def same(st,want):
 return fp(st)[:4]==want[:4] and st.st_nlink==1 and stat.S_ISREG(st.st_mode) and not getattr(st,'st_flags',0)&0x40000000
def st(p):
 try:return p.lstat()
 except FileNotFoundError:return None
def dcheck(p,vol=None):
 a=p.lstat()
 must(stat.S_ISDIR(a.st_mode) and (vol is None or a.st_dev==vol),'目录身份不符')
 return a.st_dev
def mounted():
 server=mount_source(V)
 if server is None:return False
 must(server==identity['server'],'挂载来源不符')
 return True
def check_dest():
 must(mounted(),'离线')
 dev=dcheck(V)
 checked_directory(M,V,dev)
 marker=M/'sync.id'
 st=marker.lstat()
 must(stat.S_ISREG(st.st_mode) and st.st_dev==dev and st.st_size<128 and
      marker.read_text().strip()==identity['marker'],'目标标记不匹配')
 return dev
def reconnect():
 # The operating system or the user owns credentials and reconnection.
 return mounted()
skip=re.compile(r'(?i)(^~\$|^\.|^~|^__(pycache|MACOSX)__$|^(?:node_modules|venv|conflicts|history|__MACOSX|Thumbs\.db|desktop\.ini)$|(?:\.part|\.partial|\.crdownload|\.download|\.tmp|\.temp|\.sw[pox]|\.icloud|\.aria2|\.pyc|\.lock|\.lck|\.photoslibrary|\.sparsebundle|\.app|\.pkg|\.sqlite3?|\.db3?|\.duckdb|\.db-(?:wal|shm|journal)|-(?:wal|shm|journal)|\.pem|\.ppk|\.pfx|\.p12|\.kdbx|\.keychain-db|\.mobileconfig|\.ovpn|~)$|密码|口令|主机信息|密钥|私钥|授权码|登录凭据|身份证|助记词|password|secret|api[_ -]?key|credentials?|^id_(?:rsa|ed25519|ecdsa)|^auth\.json$|^token\.json$)')
protect=re.compile(r'(?i)(/\.git/|\.env($|\.)|^~\$|(?:^|/)(?:\.aws|\.ssh|\.docker|\.gnupg|\.codex|\.config|\.antigravity|\.kube|\.gemini|\.claude|\.obsidian|\.npmrc|\.netrc|\.pki|secrets?|__pycache__|node_modules|site-packages|\.venv|venv|\.zfs|\.DS_Store|temp|\.Trash|keychains?|Cookies|Local State|Login Data|session|account|_credentials)(?:/|$)|\.photoslibrary|\.photolibrary|(?:^|/)(photos|family|照片|证件|家庭相册|个人证件|证件照)(/|$)|手机验证码|主机信息|登录信息|登录状态|api[_ -]?key|token|password|private[_ -]?key|授权码|证件|身份证|护照|银行卡|^[.].*|\.ovpn$|\.pem$|\.key$|\.p12$|\.pfx$|\.crt$|\.kdbx$|\.heic$|\.har$|\.sqlite3?$|\.duckdb$|\.swp$|\.download$|\.icloud$|\.partial$|\.aria2$|\.keychain-db$|\.mobileconfig$|id_ed25519|id_rsa|\.part$|\.tmp$|\.log$|\.session$|\.pb$)')
def digest(path,expected=None):
 if expected is not None:return once(path,expected)
 # SMB may finalise the modification time after close. Require a stable re-read.
 for attempt in range(4):
  try:return once(path,None)
  except Stop as ex:
   if str(ex)!='NAS 文件正在变动' or attempt==3:raise
   time.sleep(0.65)
def once(path,expected):
 before=path.lstat()
 must(stat.S_ISREG(before.st_mode) and before.st_nlink<=1,'非普通文件')
 if expected:
  must(same(before,expected) and before.st_dev==identity['dev'] and not getattr(before,'st_flags',0)&0x40000000,'本机仍在写入')
 h=hashlib.sha256();n=0
 with os.fdopen(os.open(path,os.O_RDONLY|os.O_NOFOLLOW),'rb')as f:
  while True:
   b=f.read(1024*1024)
   if not b:break
   h.update(b);n+=len(b)
  end=os.fstat(f.fileno())
 after=path.lstat()
 if expected:must(same(end,expected) and same(after,expected),'本机仍在写入')
 else:must(after.st_size==before.st_size and after.st_mtime_ns==before.st_mtime_ns,'NAS 文件正在变动')
 must(n==before.st_size,'文件长度变动')
 return h.hexdigest()
def prepare(rel,v):
 p=N
 for name in P(rel).parts[:-1]:
  must(name not in ('','.','..') and not name.startswith('/'),'路径无效')
  p=p/name
  try:dcheck(p,v)
  except FileNotFoundError:
   p.mkdir(mode=0o700);dcheck(p,v)
 return p/P(rel).name
def rootcheck(k):
 p=H/k;a=p.lstat()
 must(stat.S_ISDIR(a.st_mode) and [a.st_dev,a.st_ino]==rootset[k] and p.resolve()==p,'源目录被替换或不可访问')
def blocked(k,rel,s):
 sub=rel[len(k)+1:]
 return (s.st_dev!=identity['dev'] or getattr(s,'st_flags',0)&0x40000000 or stat.S_ISLNK(s.st_mode)
  or hashlib.sha256(rel.encode()).hexdigest() in deny or bool(skip.search(P(rel).name)) or bool(protect.search(sub))
  or any(x.startswith('.') for x in sub.split('/')))
def inspect(k):
 rootcheck(k)
 todo=[H/k];paths={}
 mounts=set()
 for line in sp.check_output(['/sbin/mount'],text=True,timeout=7).splitlines():
  loc=line.partition(' on ')[2].rsplit(' (',1)[0]
  if loc.startswith(str(H/k)+'/'):mounts.add(loc)
 while todo:
  root=todo.pop()
  try:
   with os.scandir(root)as it:
    for e in it:
     rel=os.path.relpath(e.path,H)
     if e.path in mounts or hashlib.sha256(rel.encode()).hexdigest() in deny:continue
     try:a=e.stat(follow_symlinks=False)
     except FileNotFoundError:continue
     if blocked(k,rel,a):continue
     if stat.S_ISDIR(a.st_mode):
      if e.path not in mounts:todo.append(P(e.path))
     elif stat.S_ISREG(a.st_mode) and a.st_nlink==1:
      paths[rel]=[a.st_size,a.st_mtime_ns,a.st_ino]
  except FileNotFoundError:continue
 rootcheck(k);return paths
def validate(src,k,rel,t):
 rootcheck(k)
 must(src.resolve()==src and H/k in src.parents,'路径不符')
 a=src.lstat();must([a.st_size,a.st_mtime_ns,a.st_ino]==t and not blocked(k,rel,a) and stat.S_ISREG(a.st_mode) and a.st_nlink==1,'文件尚未稳定')
 if any(os.path.lexists(str(src)+z) for z in ('.aria2','.part','.crdownload','.download','.tmp','-wal','-journal','-shm')):raise Stop('下载未完成')
 with os.fdopen(os.open(src,os.O_RDONLY|os.O_NOFOLLOW),'rb') as f:
  b=f.read(65536)
 if b.startswith(b'SQLite format 3\0') or (b'\0' not in b[:8192] and secret.search(b)):raise Stop('数据库或受保护材料')
 if b[:4]==b'PK\x03\x04' and src.suffix.lower() in ('.zip','.jar','.whl','.npz'):
  with zipfile.ZipFile(src)as z:
   if any(protect.search(n) or skip.search(P(n).name) for n in z.namelist() if n and P(n).name):raise Stop('压缩包含需复核的条目')
 return fp(a)
