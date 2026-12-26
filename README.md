# Project Sync

在 Mac 本地编辑项目，把新增和修改的普通文件单向传到已挂载的 SMB 共享。网络中断时保留本地工作副本和待传队列。菜单栏显示进度、冲突和需要复查的文件。

**macOS · Python 3.9+ 标准库 · Objective-C / AppKit**

## 文件会怎样变化

| 操作 | 结果 |
| --- | --- |
| 新增或更新本地文件 | 等待文件稳定，暂存、核对 SHA-256，再发布并回读 |
| 连接中断 | 重新挂载同一卷后核实目标和暂存前缀，符合条件时继续传输 |
| 上传已成功但未收到回执 | 根据远端内容确认，不重复发布 |
| 两端都修改 | 检测到差异时保留远端稿，把本地稿另存到冲突目录 |
| 本地删除或改名 | 不在 NAS 上联动删除，旧路径可能保留 |
| 只修改 NAS 上的文件 | 不会自动下载覆盖 Mac |

本工具保留本地文件。需要按需下载、共享编辑或独立备份时，请另外选择相应工具。同一目录请只运行一套同步程序。

## 先运行隔离测试

需要 macOS、Xcode Command Line Tools 和可用的 `/usr/bin/python3`。测试使用临时目录和模拟挂载，不需要 NAS 账号，也不读取现有同步台账。

```sh
/usr/bin/python3 -IB tests/test_sync.py
./build.sh
```

输出为 `build/Project Sync.app`，使用本机临时签名。构建不会安装、启动程序或修改登录项。

## 配置首次同步

1. 用 Finder 连接 SMB 共享。在共享内准备一个**已有、完全空白且仅当前账号可写的专用目录**。首次测试建议使用不含个人信息的样例文件。
2. 创建本地源目录，复制配置。示例目录只是示范，请按实际位置修改。

   ```sh
   mkdir -p ~/Desktop/project/notes ~/Desktop/project/study
   cp config.example.json config.json
   ```
3. 编辑 `config.json`。将 `mount` 设为 Finder 挂载点，例如 `/Volumes/ExampleShare`。将 `destination` 设为共享内的相对目录，例如 `MyWorkspace`。映射左侧相对于 Mac 用户主目录，右侧相对于这处远端专用目录。不要填写密码。
4. 预览目录对应关系。预览检查目录条件，不会执行传输。

   ```sh
   /usr/bin/python3 -IB tools/setup.py config.json
   ```

5. 确认后初始化本地状态和远端标记，再打开菜单栏应用。

   ```sh
   /usr/bin/python3 -IB tools/setup.py config.json --apply
   open "build/Project Sync.app"
   ```

应用启动后开始扫描。macOS 若提示文件夹访问权限，只授予实际需要的目录。可从“查看同步明细”检查状态。需要开机自动启动时，把构建好的应用放到稳定位置，再添加到 macOS 登录项。

## 边界

- 公开版通过 Finder 已挂载的 SMB 卷工作。断网后，操作系统或用户负责恢复挂载。程序核对挂载来源、目录身份与标记后继续处理。
- 源目录是主目录下 Desktop、Documents 或 Projects 的子目录。目标使用 research 或 private 的子目录。不同映射不可重叠。不要把活动数据库、凭据或唯一副本放入同步范围。过滤规则不能识别所有敏感内容。
- 临时文件和旧版位于远端专用目录的 `.project-sync` 下。冲突件位于 `private/inbox/sync-conflicts`。请预留空间，历史和异常残片不会自动清空。
- 多客户端同时写入时，核对目标与最终改名之间存在竞争窗口。部分 SMB 共享不支持排他改名，程序会复查目标再改名。请避免并发编辑同一路径。
- “已跟上”表示本轮已登记范围内的变动已处理。回读与空闲抽查不能代替离线备份，文件内容校验也不包含扩展属性和权限。

[维护与恢复](docs/maintenance.md) · [配置示例](config.example.json) · [版本记录](CHANGELOG.md)
