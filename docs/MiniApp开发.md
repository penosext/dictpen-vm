# 在词典笔整机里开发 MiniApp

1.6.0 可以从控制台直接启动 AMR，也可以让控制台监视源码。两条路径都用所选机型的固件和 MiniApp 框架。保存一次开发快照后，日常调试可以跳过固件引导。

## 首次准备

1. 按[安装说明](发布说明.md#2-装起来)准备运行环境、对应机型的镜像和依赖。运行 `python -m pip install -r requirements.txt` 安装控制台依赖。宿主机需有可用的 `ssh` 和项目生成的客机密钥。
2. 在项目根目录运行 `python scripts/dpctl.py console`。也可以在 Windows 双击 `vm-console.cmd`，在 Linux 运行 `sh ./vm-console.sh`。
3. 选择机型。新环境先点「启动」，等固件进入可操作的首页，再点「关机」。这会准备该机型的普通状态盘。已有可用状态盘可省略这一步。
4. 点工具栏「小程序开发」→「创建开发快照」。等待控制台确认首页、SSH 和 MiniApp 调试服务就绪。首次准备会复制状态盘并保存内存，请给临时文件和快照留出空间。S6 Pro 和 X7 还会核对首页布局，在卡片之间的空白处初始化触摸。

首次空盘启动可能停在厂商标志上数分钟，固件仍在展开预置应用。请等待可操作的首页。如果设备显示「开始激活」，先按固件提示完成初始化。应用进程或调试套接字存在时，界面也可能还没有准备好。

每个机型有一份快速启动快照。「重建开发快照」成功后会替换该机型先前的快照。要保留旧环境，先在关机时备份 `vm/`。启动文件、固件、内存或 CPU 配置变更后，建议正常冷启动一次、关机，再从当前状态盘重建。

## 已有 AMR

没有现成应用时，可下载[计数器 AMR](https://github.com/penosext/dictpen-vm/releases/download/1.6.0/dictpen-counter-1.6.0.amr)（[SHA-256](https://github.com/penosext/dictpen-vm/releases/download/1.6.0/dictpen-counter-1.6.0.amr.sha256)）。这是用发行包中的 `examples/counter` 编译的示例。

在「运行 AMR」选择本地文件，点「启动并监视」。外部构建器每次更新同一个文件时，控制台会尝试重新安装并打开。只想运行一次时取消勾选「文件更新后自动重新安装并打开」，点「启动一次」。这条路径无需 Node.js 或 SDK。

## 从源码开发

先安装 Node.js，并准备好已安装依赖的 **`aiot-vue-cli` 1.0.32**。SDK 栏应指向该包本身，例如 `D:\dev\node_modules\aiot-vue-cli`。目录里应有该版本的 `package.json` 和 `src/`。从工程目录浏览选择时，控制台会尝试识别工程内的这个包。发行包不含 SDK。

1. 选「从源码开发」→「载入计数器示例」，确认工程指向 `examples/counter`，填好 SDK 目录。
2. 点「编译并启动」。在屏幕上的蓝色区域点一下 `Tap +1`，应看到右侧数字从 0 变为 1。
3. 修改 [index.vue](../examples/counter/src/pages/index/index.vue) 里的 `BUILD A10` 并保存。等待屏幕显示新文字，计数会重新从 0 开始。修改示例会改动磁盘上的文件，想保留原样可以先复制整个目录。
4. 在「命令」页查看构建和安装结果。点「停止重载」会结束监视并保留正在运行的整机。关窗也会结束监视。要结束整机，请使用「关机」或 `python scripts/dpctl.py down`。

只打开可信的工程和 SDK。程序在临时副本中调用本机 Node.js 和 SDK，编译器会以当前用户的权限执行。工程至少需要 `package.json`、`src/app.js` 和 `src/app.json`。监视范围包括 `package.json`、`src/`、`assets/`、`libs/` 和 `jsworkers/`，其中不接受软链接或 Windows 目录联接。依赖自定义构建步骤的工程可用自己的构建器输出 AMR，再选择「运行 AMR」。

源码变化后，构建器先校验新包，成功才原子替换临时 AMR。编译或校验失败时保留上次构建，修正后再保存即可。重载会重新打开小程序，内存中的页面状态会重置。安装失败或固件返回错误时请检查「命令」页，不能仅凭构建成功判断小程序已运行。

## 用命令行启动

以下以 A7 Pro 为例，在整机关机时创建开发快照。如果已经有快照，需要替换时才在第一条命令末尾加 `--force`。

```sh
python scripts/dpctl.py fast save --pack a7pro --for-miniapp
python scripts/dpctl.py fast status --pack a7pro
```

确认输出里有 `amr_ready=True`，再按需选一条命令。请替换本机 AMR 或 SDK 路径。同一时间只能运行一台整机。

```sh
python scripts/dpctl.py up --pack a7pro --fast --amr ./demo.amr
python scripts/dpctl.py up --pack a7pro --fast --amr ./demo.amr --watch-amr
python scripts/dpctl.py up --pack a7pro --fast --project ./examples/counter --sdk ./node_modules/aiot-vue-cli
```

- 监视期间按 `Ctrl+C` 结束监视，整机继续运行。由编辑器或父进程管理时，可加 `--until-eof`，关闭标准输入管道即可停止监视。
- 仅当构建器先写完整的临时包、再原子替换目标文件时，才用 `--watch-amr-atomic` 代替 `--watch-amr`。普通覆盖写入使用 `--watch-amr`。
- 命令行默认打开显示窗口。如需单独连接控制台，可在 `up` 命令后加 `--display none`，再在另一个终端执行 `python scripts/dpctl.py console`。若需要声音，请关机后用「启动」冷启动。
- `python scripts/dpctl.py standby` 暂停客机执行，保留内存和端口。`python scripts/dpctl.py resume` 原地唤醒。请先停止重载，再进入待机。退出 QEMU 会结束会话。控制台「暂停画面」只暂停取帧，客机仍在运行。

## 暂停开发，保留当前现场

先点「停止重载」，再打开「关机」旁的下拉菜单，选择「整机待机」。控制台会显示「唤醒整机」。只要 QEMU 仍在运行，重开控制台也可唤醒同一台虚拟机。客机暂停期间仍保留内存和端口，唤醒后可以继续操作刚才的小程序。待机不会替你保存宿主机上的工程，也不会自动恢复已停止的源码监视。

## 用 bwrap 连续换包

要单独测试已有 AMR 时，可以用 bwrap 的实验性开发会话。先完成对应机型的整机首启并关机。Windows 需要 `qemu-system-x86_64` 和 `qemu-img`，首次启动辅助机可能需要联网下载 Debian 镜像或安装依赖。

```sh
python scripts/dpctl.py up --mode bwrap --pack s6pro --amr ./demo.amr --dev-session --watch-amr
```

第一次运行通过常规引导准备与辅助盘匹配的内核和初始内存盘。看到首帧后正常关闭窗口，下一次同机型启动会校验缓存。校验通过时自动直启，缓存缺失或失效时重新准备。`--watch-amr` 监视文件变化，`--dev-session` 也支持手动复用已打开的同机型会话。两者都不与手动指定内核的 `--direct-init` 一起使用。

本轮在 A6 Pro、A7P 和 A7 Pro 的 bwrap 会话中观察到固件进程退出码 139。如果遇到同样的问题，请从「启动」进入整机，确认首页可用后关机，再从「小程序开发」创建开发快照并运行同一个 AMR。程序会保留错误信息，不会自动重试或切换启动模式。

bwrap 关窗会结束该会话。需要调试固件首页、系统服务或完整的启动过程时，请使用整机。

## 数据与排查

开发快照独立于 `vm/state-<机型>.img`。快照会话内的改动不会写回普通状态盘，下次恢复从保存点重新开始。需要保留的客机文件请在关机前导出。宿主机的源码修改照常保留。

| 现象 | 检查项 |
| --- | --- |
| 「小程序开发」灰色 | 等首次固件扫描结束，确认已选机型、镜像齐全、没有运行中的整机或正在保存的快照。 |
| 提示没有开发快照 | 确认本机型已经正常启动过且已关机。旧版普通快照需要通过「重建开发快照」升级。 |
| 持续显示「开始激活」 | 已识别的 A6 Pro、A7 Pro 静态提示持续约 20 秒时会中止开发快照保存。旧快照保留。完成固件初始化并确认首页可操作后再试。 |
| 编译失败 | 确认 `node --version` 能执行、SDK 版本和目录正确、工程文件完整。按「命令」页记录修正。 |
| 编译完成后不显示或无法点击 | 确认 MiniApp 调试服务可用、AMR 兼容，必要时重新冷启动并重建开发快照。保留型号、显示后端和「命令」页的错误信息。 |
| 想用 bwrap | 「启动小程序」中的 bwrap 路径仍可用，准备方式见[启动方式](../README.md#启动方式)。 |
