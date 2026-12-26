#import <Cocoa/Cocoa.h>
#import <sys/file.h>
#import <unistd.h>
#import <sys/stat.h>

@interface Pilot:NSObject <NSApplicationDelegate>
@property(strong) NSStatusItem *item;
@property(strong) NSTask *job;
@property(strong) NSMenuItem *current,*counts,*pauseAction;
@property(copy) NSString *r;
@end
@implementation Pilot
-(NSString*)file:(NSString*)n{return [self.r stringByAppendingPathComponent:n];}
-(BOOL)has:(NSString*)n{return [[NSFileManager defaultManager]fileExistsAtPath:[self file:n]];}
-(void)flag:(NSString*)s on:(BOOL)on{
 if(on){[@"1" writeToFile:[self file:s] atomically:YES encoding:NSUTF8StringEncoding error:NULL];}
 else{[[NSFileManager defaultManager]removeItemAtPath:[self file:s] error:NULL];}
}
-(NSMenuItem*)add:(NSString*)label menu:(NSMenu*)m action:(SEL)sel{
 NSMenuItem *q=[[NSMenuItem alloc]initWithTitle:label action:sel keyEquivalent:@""];
 q.target=self;[m addItem:q];return q;
}
-(void)launchWorker{
 if(self.job.running)return;
 int l=open([[self file:@"run.lock"] fileSystemRepresentation],O_RDWR|O_CREAT,0600);
 if(l<0)return;
 if(flock(l,LOCK_EX|LOCK_NB)){close(l);return;}
 flock(l,LOCK_UN);close(l);
 [self flag:@"quit" on:NO];
 NSTask *t=[NSTask new];t.executableURL=[NSURL fileURLWithPath:@"/usr/bin/python3"];
 t.arguments=@[@"-IBu",[NSBundle.mainBundle pathForResource:@"worker" ofType:@"py"]];
 t.standardInput=[NSFileHandle fileHandleWithNullDevice];
 t.standardOutput=[NSFileHandle fileHandleWithNullDevice];
 NSString *log=[self file:@"runtime.log"];
 if(![self has:@"runtime.log"])[[NSFileManager defaultManager]createFileAtPath:log contents:[NSData data] attributes:@{NSFilePosixPermissions:@0600}];
 NSFileHandle *out=[NSFileHandle fileHandleForWritingAtPath:log];[out seekToEndOfFile];t.standardError=out;
 if([t launchAndReturnError:NULL])self.job=t;
}
-(void)refresh:(id)sender{
 NSData *d=[NSData dataWithContentsOfFile:[self file:@"status.json"]];
 NSDictionary *s=d?[NSJSONSerialization JSONObjectWithData:d options:0 error:NULL]:nil;
 NSString *tag=s[@"mode"]?:@"准备中";
 if([self has:@"pause"])tag=@"已暂停";
 if(self.job && !self.job.running)tag=@"已停止";
 self.item.button.title=[NSString stringWithFormat:@"NAS %@",[tag isEqualToString:@"已跟上"]?@"✓":tag];
 self.item.button.toolTip=@"Mac 项目同步";
 self.current.title=[@"Mac 项目同步 · " stringByAppendingString:tag];
 self.counts.title=[NSString stringWithFormat:@"增量已核 %@   待传 %@   冲突 %@   待核 %@",s[@"verified"]?:@0,s[@"pending"]?:@0,s[@"conflicts"]?:@0,s[@"skipped"]?:@0];
 self.pauseAction.title=([self has:@"pause"]||[tag isEqualToString:@"已停止"])?@"继续项目同步":@"暂停项目同步";
}
-(void)applicationDidFinishLaunching:(NSNotification*)note{
 self.r=[NSHomeDirectory() stringByAppendingPathComponent:@"Library/Application Support/ProjectSync"];
 self.item=[[NSStatusBar systemStatusBar] statusItemWithLength:NSVariableStatusItemLength];
 if(![self has:@"identity.json"]||![self has:@"baseline.ok"]){
  NSAlert *alert=[NSAlert new]; alert.messageText=@"请先配置同步目录";
  alert.informativeText=@"先按照 README 使用 tools/setup.py 绑定本地目录与 SMB 共享。";
  [alert runModal];[NSApp terminate:self];return;
 }
 NSMenu *m=[NSMenu new]; self.current=[self add:@"项目同步" menu:m action:NULL];self.counts=[self add:@"准备中" menu:m action:NULL];
 [m addItem:NSMenuItem.separatorItem];[self add:@"打开首个项目目录" menu:m action:@selector(local:)];[self add:@"打开 NAS 个人目录" menu:m action:@selector(remote:)];[self add:@"查看同步明细" menu:m action:@selector(report:)];[self add:@"重新检查全部项目" menu:m action:@selector(rescan:)];
 [m addItem:NSMenuItem.separatorItem];self.pauseAction=[self add:@"暂停项目同步" menu:m action:@selector(toggle:)];
 [self add:@"退出 Project Sync" menu:m action:@selector(quit:)];
 self.item.menu=m;[self launchWorker];[self refresh:nil];[NSTimer scheduledTimerWithTimeInterval:3 target:self selector:@selector(refresh:) userInfo:nil repeats:YES];
}
-(NSDictionary*)binding {
 NSData *raw=[NSData dataWithContentsOfFile:[self file:@"identity.json"]];
 return raw?[NSJSONSerialization JSONObjectWithData:raw options:0 error:nil]:nil;
}
-(void)local:(id)sender {
 NSString *root=[[[self binding][@"roots"] allKeys] sortedArrayUsingSelector:@selector(compare:)].firstObject;
 if(root)[[NSWorkspace sharedWorkspace]openURL:[NSURL fileURLWithPath:[NSHomeDirectory() stringByAppendingPathComponent:root] isDirectory:YES]];
}
-(void)remote:(id)sender {
 NSDictionary *b=[self binding];
 NSString *path=[b[@"mount"] stringByAppendingPathComponent:b[@"destination"]];
 if(path && [NSFileManager.defaultManager fileExistsAtPath:path])[[NSWorkspace sharedWorkspace]openURL:[NSURL fileURLWithPath:path isDirectory:YES]];
}
-(void)rescan:(id)sender{[self flag:@"rescan" on:YES];}
-(void)report:(id)sender{[[NSWorkspace sharedWorkspace]openURL:[NSURL fileURLWithPath:[self file:@"status.html"]]];}
-(void)toggle:(id)sender{
 if(self.job && !self.job.running){[self flag:@"pause" on:NO];[self launchWorker];}
 else [self flag:@"pause" on:![self has:@"pause"]];
 [self refresh:nil];
}
-(void)quit:(id)sender{[self flag:@"quit" on:YES];[NSApp terminate:self];}
-(void)applicationWillTerminate:(NSNotification*)note{[self flag:@"quit" on:YES];}
@end
int main(int argc,const char* argv[]){
 @autoreleasepool{umask(0077);NSApplication *app=[NSApplication sharedApplication];[app setActivationPolicy:NSApplicationActivationPolicyAccessory];Pilot *pilot=[Pilot new];app.delegate=pilot;[app run];}
 return 0;
}
