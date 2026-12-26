"""Durable, one-way Project Sync writes. Uses the original mapping and identity checks."""
import os, stat, time, json, re, uuid, ctypes, hashlib, errno
from pathlib import Path as P

BLOCK = 1024*1024
def check(ok, message):
    if not ok:
        raise Guard(message)
class Guard(Exception):
    pass
class Damaged(Guard):
    pass

def exclusive(src,dst):
    # Darwin RENAME_EXCL: a concurrent create must never replace a remote file.
    move=ctypes.CDLL(None,use_errno=True).renamex_np
    move.argtypes=ctypes.c_char_p,ctypes.c_char_p,ctypes.c_uint
    if move(os.fsencode(src),os.fsencode(dst),4):
        error=ctypes.get_errno()
        if error not in (errno.ENOTSUP,errno.EOPNOTSUPP):raise OSError(error,os.strerror(error))
        # SMBFS rejects RENAME_EXCL. Recheck after that round-trip. A racing
        # independent writer is not serialized by POSIX rename on a network FS.
        check(src.lstat().st_dev==dst.parent.lstat().st_dev,'禁止跨卷发布')
        regular(src.lstat())
        try:dst.lstat()
        except FileNotFoundError:
            os.rename(src,dst)
        else:raise FileExistsError(errno.EEXIST,'同名文件已出现')

def regular(s):
    check(stat.S_ISREG(s.st_mode) and s.st_nlink<=1,'不是独立的普通文件')

class Engine:
    def __init__(self, api, db):
        self.a=api
        self.db=db
        self.cache={}
        self.pending={}
        self.checked=0
        self.recovered=0
        db.execute('PRAGMA synchronous=FULL')
        with db:
            db.execute('CREATE TABLE IF NOT EXISTS ps_queue(path TEXT PRIMARY KEY,root TEXT NOT NULL,stamp TEXT NOT NULL,txn TEXT,tries INTEGER NOT NULL DEFAULT 0)')
            db.execute('CREATE TABLE IF NOT EXISTS ps_review(path TEXT PRIMARY KEY,reason TEXT NOT NULL)')
        for rel,k,t in db.execute('SELECT path,root,stamp FROM ps_queue'):
            check(k in api.rootset and rel.startswith(k+'/') and '..' not in P(rel).parts,'待传来源需核实')
            self.pending[rel]=(json.loads(t),time.monotonic(),k)

    def scan(self,k):
        a=self.a
        snap=a.inspect(k)
        if k not in self.cache:
            self.cache[k]={r[0]:list(r[1:]) for r in self.db.execute(
                'select path,n,mt,ino from files where substr(path,1,?)=?',(len(k)+1,k+'/'))}
        prev=self.cache[k]
        fresh={rel:(t,time.monotonic(),k) for rel,t in snap.items()
               if (t!=prev.get(rel) or rel in self.pending) and
               (rel not in self.pending or self.pending[rel][0]!=t)}
        gone=[rel for rel,(_,_,root) in self.pending.items() if root==k and rel not in snap]
        if fresh or gone:
            with self.db:
                for rel,(t,_,root) in fresh.items():
                    self.db.execute('insert into ps_queue(path,root,stamp) values(?,?,?) on conflict(path) do update set stamp=excluded.stamp,tries=0',(rel,root,json.dumps(t)))
                for rel in gone:
                    row=self.db.execute('select txn from ps_queue where path=?',(rel,)).fetchone()
                    if row and row[0]:
                        self.db.execute("insert or replace into ps_review values(?,?)",(rel,'源文件移走或受限，未完成记录已保留，请复查'))
                        a.event('unavailable',rel=rel,tx=json.loads(row[0])['id'])
                    else:self.db.execute('delete from ps_queue where path=?',(rel,))
            self.pending.update(fresh)
            for rel in gone:self.pending.pop(rel,None)
        return set(fresh)|set(gone)

    def retry(self,rel):
        with self.db:
            self.db.execute('update ps_queue set tries=tries+1 where path=?',(rel,))
        n=self.db.execute('select tries from ps_queue where path=?',(rel,)).fetchone()
        return min(120,4*2**min(5,max(0,n[0]-1))) if n else 8

    def point(self,name,path):
        # QA substitutes a fault handler only on the isolated fixture instance.
        pass

    def guard(self,v,target):
        a=self.a
        check(a.check_dest()==v,'卷已变化')
        p=a.N
        for name in target.relative_to(p).parts[:-1]:
            check(name not in ('','.','..'),'目录异常')
            p=p/name
            a.dcheck(p,v)

    def observed(self,path):
        s=self.a.st(path)
        if s is None:return None
        regular(s)
        return self.a.digest(path)

    def stage(self,src,dst,h,step,stamp=None):
        # Resume only after a byte comparison of the complete existing prefix.
        a=self.a
        ss=src.lstat();regular(ss)
        if stamp:check(a.same(ss,stamp),'本机文件已变')
        old=a.st(dst)
        if old:regular(old)
        size=ss.st_size
        with os.fdopen(os.open(src,os.O_RDONLY|os.O_NOFOLLOW),'rb') as fi:
            check(a.fp(os.fstat(fi.fileno()))[:4]==a.fp(ss)[:4],'读取时文件变化')
            offset=0
            if old is not None:
                if old.st_size>size:raise Damaged('临时文件超长')
                with os.fdopen(os.open(dst,os.O_RDONLY|os.O_NOFOLLOW),'rb') as prev:
                    while offset<old.st_size:
                        chunk=prev.read(min(old.st_size-offset,BLOCK))
                        if not chunk or fi.read(len(chunk))!=chunk:raise Damaged('中断前缀不一致')
                        offset+=len(chunk)
                if offset:a.event('prefix-verified',bytes=offset,step=step)
            if offset<size or old is None:
                flags=(os.O_APPEND if old is not None else os.O_CREAT|os.O_EXCL)
                with os.fdopen(os.open(dst,flags|os.O_NOFOLLOW|os.O_WRONLY,0o600),'ab') as fo:
                    s=os.fstat(fo.fileno());regular(s)
                    check(s.st_size==offset and (old is None or s.st_ino==old.st_ino),'暂存身份改变')
                    while offset<size:
                        b=fi.read(min(size-offset,BLOCK))
                        check(b,'传输期间文件缩短')
                        fo.write(b);offset+=len(b)
                        self.point(step+'-block',dst)
                    fo.flush();os.fsync(fo.fileno())
            check(a.fp(os.fstat(fi.fileno()))[:4]==a.fp(ss)[:4] and
                  a.fp(src.lstat())[:4]==a.fp(ss)[:4],'复制期间源文件改变')
        self.point(step+'-staged',dst)
        if self.observed(dst)!=h:raise Damaged('暂存回读不符')

    def locations(self,j):
        a=self.a
        check(re.fullmatch(r'[a-f0-9]{32}',j['id']) and re.fullmatch(r'[0-9]{8}-[0-9]{6}',j['date']),'暂存日志异常')
        temp=a.M/('.ps-'+j['id']+'.part')
        hist=a.M/('version-'+j['date']+'-'+j['id'])/P(j['dst']).name
        return temp,hist

    def retain(self,j,v,target,hist):
        a=self.a
        if a.st(hist.parent) is None:hist.parent.mkdir(mode=0o700)
        a.dcheck(hist.parent,v)
        if a.st(hist) is None:
            oldpart=a.M/('.prev-'+j['id']+'.part')
            self.stage(target,oldpart,j['prior'],'history')
            exclusive(oldpart,hist)
        check(self.observed(hist)==j['prior'],'历史回读不符')
        self.point('history-ready',hist)

    def abandon(self,rel,j,v):
        # Move *only* our private partials aside. Never remove a final or a source.
        a=self.a
        temp,hist=self.locations(j)
        self.guard(v,temp)
        for tmp in (temp,a.M/('.prev-'+j['id']+'.part')):
            s=a.st(tmp)
            if s is not None:
                regular(s)
                q=a.M/('.review-'+uuid.uuid4().hex+'.part')
                exclusive(tmp,q)
                a.event('stage-review',rel=rel,name=q.name,tx=j['id'])
        with self.db:self.db.execute('update ps_queue set txn=null where path=?',(rel,))

    def commit(self,rel,j,k,v,again=False):
        a=self.a
        target=a.N/j['actual']
        self.guard(v,target)
        check(self.observed(target)==j['h'],'发布后回读不同，未确认')
        if j['kind']=='updated':
            tmp,hist=self.locations(j)
            a.dcheck(hist.parent,v)
            check(self.observed(hist)==j['prior'],'未找到可核对的旧版')
            a.event('preserved',rel=rel,old=j['prior'],history=str(hist.relative_to(a.N)))
        t=j['t']
        a.rootcheck(k)
        self.point('before-receipt',target)
        with self.db:
            self.db.execute('''insert into files(path,dst,n,mt,ino,h,base,result,remote,seen)
              values(?,?,?,?,?,?,?,?,?,?) on conflict(path) do update set
              n=excluded.n,mt=excluded.mt,ino=excluded.ino,h=excluded.h,
              base=excluded.base,result=excluded.result,remote=excluded.remote,seen=excluded.seen''',
              (rel,j['dst'],*t,j['h'],j['prior'] if j['kind']=='conflict' else j['h'],j['kind'],j['actual'],int(time.time())))
            self.db.execute('delete from ps_queue where path=?',(rel,))
            self.db.execute('delete from ps_review where path=?',(rel,))
        if k in self.cache:self.cache[k][rel]=t
        self.pending.pop(rel,None)
        self.checked+=1
        self.recovered+=int(again)
        a.event(j['kind'],rel=rel,dst=j['actual'],sha=j['h'],recovered=again)
        return j['kind']

    def process(self,rel):
        a=self.a
        t,_,k=self.pending[rel]
        src=a.H/rel
        stamp=a.validate(src,k,rel,t)
        h=a.digest(src,stamp)
        dst,key=a.resolve(rel)
        # Some authorized parent directories have a more specific destination mapping.
        # The source boundary is still the registered root; never broaden it.
        check(k in a.rootset and (key==k or key.startswith(k+'/')) and
              a.norm(rel).startswith(key+'/') and rel.startswith(k+'/') and
              dst.startswith(('research/','private/')) and '..' not in P(dst).parts,'项目入口需复查')
        earlier=self.db.execute('select h,base,result,remote,dst from files where path=?',(rel,)).fetchone()
        check(not earlier or earlier[4]==dst,'映射改变')
        owner=self.db.execute('select path from files where dst=?',(dst,)).fetchone()
        check(not owner or owner[0]==rel,'同名映射')
        q=self.db.execute('select txn from ps_queue where path=?',(rel,)).fetchone()
        check(q is not None,'没有待传记录')
        j=json.loads(q[0]) if q[0] else None
        v=a.check_dest()
        conflict=lambda digest:'private/inbox/sync-conflicts/'+digest[:12]+'-'+hashlib.sha256(rel.encode()).hexdigest()[:10]+'/'+P(dst).name
        if j:
            check(j['dst']==dst and j['actual']==(conflict(j['h']) if j['kind']=='conflict' else dst),'待传目标改变')
            self.locations(j)
            dest=a.prepare(j['actual'],v)
            if self.observed(dest)==j['h']:
                # A disconnect may have lost just the acknowledgement.
                _,saved=self.locations(j)
                if j['kind']=='updated' and a.st(saved.parent) is None:
                    # The remote independently converged before staging our old copy.
                    j['kind']='matched'
                state=self.commit(rel,j,k,v,True)
                if j['t']!=t or h!=j['h']:
                    self.cache.get(k,{}).pop(rel,None)
                    self.scan(k)
                return state
            if j['h']!=h:
                self.abandon(rel,j,v);j=None
        target=a.prepare(dst,v)
        prior=earlier[1] if earlier else None
        remote=self.observed(target)
        if remote==h:kind='matched'
        elif not earlier and remote is None:kind='created'
        elif prior and remote==prior:kind='updated'
        else:kind='conflict'
        actual=conflict(h) if kind=='conflict' else dst
        target=a.prepare(actual,v)
        if j and (j['actual']!=actual or j['kind']!=kind):
            self.abandon(rel,j,v);j=None
        if not j:
            j=dict(id=uuid.uuid4().hex,date=time.strftime('%Y%m%d-%H%M%S'),h=h,prior=prior,dst=dst,kind=kind,actual=actual)
        j['t']=t
        with self.db:self.db.execute('update ps_queue set txn=? where path=?',(json.dumps(j),rel))
        if kind=='matched' or (kind=='conflict' and self.observed(target)==h):
            return self.commit(rel,j,k,v)
        temp,hist=self.locations(j)
        try:
            self.stage(src,temp,h,'new',stamp)
            if kind=='updated':
                check(self.observed(target)==prior,'远端已改，等待分离')
                self.retain(j,v,target,hist)
            self.point('before-publish',target)
            self.guard(v,target)
            check(a.digest(src,stamp)==h,'本机内容更新，重新排队')
            if self.observed(temp)!=h:raise Damaged('发布前暂存不符')
            if kind=='updated':
                check(self.observed(target)==prior,'远端同时修改，等待分离')
                os.replace(temp,target)
            else:
                exclusive(temp,target)
        except Damaged:
            self.abandon(rel,j,v)
            raise
        self.point('published',target)
        return self.commit(rel,j,k,v)

