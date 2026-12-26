"""Project Sync worker. agent.py stays pinned for Project History and shared rules."""
import sys, os, sqlite3, time, json, html, hashlib, fcntl, traceback
from pathlib import Path as P
sys.path.insert(0,str(P(__file__).resolve().parent))
import agent as a
from engine import Engine,Guard
R=a.R
class Worker:
    def __init__(self,db):
        self.db=db
        self.e=Engine(a,db)
        self.cold=[k for k in a.rootset if not k.startswith('Desktop/project/')]
        self.desk=[k for k in a.rootset if k not in self.cold]
        self.batch=self.cold.copy()
        self.failed={};self.held={};self.next={}
        self.seen=set();self.before=None;self.updated=0
        self.conflicts={p:'冲突副本 '+r for p,r in db.execute("select path,remote from files where result='conflict'")}
        self.reviews=dict(db.execute('select path,reason from ps_review'))
        self.verified=db.execute("select count(*) from files where seen>0 and result!='conflict'").fetchone()[0]
        self.cold_at=self.desk_at=self.reconnect_at=0
        self.audit_at=a.current()+300
        self.offline_since=None
        self.last_audit=0
        self.last_ok=''
    def scan(self,k):
        try:
            for p in self.e.scan(k):
                self.held.pop(p,None);self.next.pop(p,None)
            self.reviews=dict(self.db.execute('select path,reason from ps_review'))
            self.seen.add(k);self.failed.pop(k,None)
        except Exception as e:
            self.failed[k]='未完成目录检查 · '+type(e).__name__
            a.event('root-hold',key=k,why=type(e).__name__)
    def status(self,label,reason):
        queue=self.e.pending
        problems={**self.failed,**self.held,**self.reviews}
        sig=(label,len(queue),len(problems),len(self.seen),self.verified,len(self.conflicts),self.e.checked)
        if sig==self.before and a.current()-self.updated<35:return
        record=dict(mode=label,pending=len(queue),skipped=len(problems),verified=self.verified,
                    conflicts=len(self.conflicts),updated=a.now(),pending_names=list(queue)[:15],
                    note=reason,roots=len(self.seen),engine='1.3',session_verified=self.e.checked,
                    recovered=self.e.recovered,last_commit=self.last_ok)
        a.save(R/'status.json',record)
        table=[]
        for p,detail in list(problems.items())+list(self.conflicts.items())+[(p,'等待稳定或重试')for p in queue if p not in problems]:
            if len(table)>=75:break
            table.append('<tr><td>'+html.escape(p)+'</td><td>'+html.escape(detail)+'</td></tr>')
        if not table:table.append('<tr><td>无待处理的改动</td><td>—</td></tr>')
        template=(R/'view.tpl').read_text()
        for k,v in dict(STATE=label,PENDING=len(queue),HELD=len(problems),TIME=record['updated'],MSG=reason,COUNT=self.verified,
                        CONFLICT=len(self.conflicts),ROOTS=len(self.seen),TOTAL=len(a.rootset),TABLE=''.join(table)).items():
            template=template.replace('@@'+k,str(v))
        a.store(R/'status.html',template.encode())
        self.before=sig;self.updated=a.current()
    def process_one(self,p):
        try:
            state=self.e.process(p)
            self.next.pop(p,None);self.held.pop(p,None);self.reviews.pop(p,None)
            if state=='conflict':
                q=self.db.execute('select remote from files where path=?',(p,)).fetchone()
                self.conflicts[p]='冲突副本 '+q[0]
            else:self.conflicts.pop(p,None)
            self.last_ok=a.now()
            self.verified=self.db.execute("select count(*) from files where seen>0 and result!='conflict'").fetchone()[0]
        except Exception as e:
            wait=self.e.retry(p)
            why=str(e)[:70] if isinstance(e,(Guard,a.Stop)) else type(e).__name__
            self.held[p]=why+' · 等待自动复查'
            self.next[p]=a.current()+wait
            a.event('hold',rel=p,why=why,retry_seconds=wait)
    def audit(self):
        # Bounded verification only, no backfill of old or deliberately removed files.
        row=self.db.execute("""select rowid,path,remote,h from files where rowid>? and seen>0
           and result in ('created','updated','matched') and n<=2097152 order by rowid limit 1""",(self.last_audit,)).fetchone()
        if not row:
            self.last_audit=0
            return
        rid,p,q,h=row
        check=self.e
        if a.resolve(p)[0]!=q or p in check.pending:return
        v=a.check_dest();dest=a.N/q
        try:
            check.guard(v,dest)
            ok=check.observed(dest)==h
        except FileNotFoundError:ok=False
        if not ok:
            # A missing or edited file may be intentional. Never repair blindly.
            self.reviews[p]='NAS 文件缺失或已有变化，请复查'
            with self.db:self.db.execute('insert or replace into ps_review values(?,?)',(p,self.reviews[p]))
            a.event('audit-difference',rel=p)
        elif p in self.reviews and self.reviews[p].startswith('NAS 文件'):
            with self.db:self.db.execute('delete from ps_review where path=?',(p,))
            del self.reviews[p]
        self.last_audit=rid
    def tick(self):
        if (R/'pause').exists():
            self.status('已暂停','仅暂停本机项目上传。')
            return
        now=a.current()
        if (R/'rescan').exists():
            (R/'rescan').unlink()
            self.batch=self.cold.copy();self.desk_at=0;self.next.clear()
        if now>=self.cold_at:self.batch=self.cold.copy();self.cold_at=now+900
        items=[]
        if now>=self.desk_at:items+=self.desk;self.desk_at=now+18
        if self.batch:items.append(self.batch.pop(0))
        for k in items:self.scan(k)
        queue=self.e.pending
        online=a.mounted()
        if not online:
            if self.offline_since is None:self.offline_since=now
            if queue and now-self.offline_since>=10 and now>=self.reconnect_at:
                self.reconnect_at=now+75
                try:online=a.reconnect()
                except Exception as e:a.event('reconnect-failed',why=type(e).__name__)
            if not online:
                self.status('离线待传' if queue else '未连接','待传记录已保存在本机，重新连接后自动核对。')
                return
        if self.offline_since is not None:
            self.next.clear();self.offline_since=None
        if queue:
            self.status('待传 '+str(len(queue)),'先核对暂存内容，再更新正式文件并回读。')
            due=[p for p,(_,ts,k) in queue.items() if k in self.seen and k not in self.failed and a.current()-ts>6 and a.current()>=self.next.get(p,0)]
            for p in due[:12]:
                if (R/'quit').exists() or (R/'pause').exists():break
                if p in queue:self.process_one(p)
        elif not self.batch and now>=self.audit_at and not self.failed:
            self.audit_at=now+600
            self.audit()
        if self.conflicts:self.status('存在冲突','两边内容均保留，冲突副本在私人收件区。')
        elif self.failed or self.reviews:self.status('请复查','原件保留，详见同步明细。')
        elif self.held:self.status('待重试','未确认的写入保留在队列，重试前核对两端内容。')
        elif queue:self.status('待传 '+str(len(queue)),'等待文件稳定或重新连接。')
        elif self.batch:self.status('检查中','正在复核项目目录。')
        else:self.status('已跟上','本轮已检查登记范围的合规变动。完成写入的文件均已回读，历史归档未全盘重扫。')
    def run(self):
        while not (R/'quit').exists():
            try:self.tick()
            except Exception as e:
                a.event('retry',reason=type(e).__name__,line=traceback.extract_tb(e.__traceback__)[-1].lineno)
                self.status('待重试','检查暂未完成，记录已保存。')
                time.sleep(6)
            time.sleep(2)
        self.status('已退出','下次启动时重新核实未完成的项目。')

if __name__=='__main__':
    handle=(R/'run.lock').open('a')
    try:fcntl.flock(handle,fcntl.LOCK_NB|fcntl.LOCK_EX)
    except BlockingIOError:sys.exit(0)
    if not ((R/'files.sqlite').is_file() and (R/'baseline.ok').is_file()):sys.exit('No verified baseline')
    os.nice(10)
    db=sqlite3.connect(R/'files.sqlite',timeout=8)
    a.event('start',pid=os.getpid(),engine='1.3')
    try:Worker(db).run()
    finally:db.close()

