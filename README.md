# dictpen-vm

在 Windows 或 Linux 上用 QEMU 运行有道词典笔固件。Windows 无需 WSL。支持 A6 Pro、A7 Pro、A7P、P5、S6 Pro、S7 Pro、X3S342、X5 Pro、X6 Pro 和 X7。

**[1.6.0 正式版](https://github.com/penosext/dictpen-vm/releases/tag/1.6.0)** · [下载 ZIP](https://github.com/penosext/dictpen-vm/releases/download/1.6.0/dictpen-vm-1.6.0.zip) · [SHA-256](https://github.com/penosext/dictpen-vm/releases/download/1.6.0/dictpen-vm-1.6.0.zip.sha256) · [计数器 AMR](https://github.com/penosext/dictpen-vm/releases/download/1.6.0/dictpen-counter-1.6.0.amr)

[整机 MiniApp 开发](docs/MiniApp开发.md) · [更新说明](docs/发布说明.md) · [整机验收和性能数据](docs/1.6.0验收.md)

## 最快上手

解压发行包，在项目目录安装依赖。

```sh
python scripts/bootstrap.py
python -m pip install -r requirements.txt
```

固件镜像需要单独准备。多数机型可由 `bootstrap.py` 下载，X6 Pro 和 X7 按说明手动提取。只检查依赖可运行 `python scripts/bootstrap.py --check`。[镜像与安装说明](docs/发布说明.md#3-镜像下载与命名) · [Linux 宿主说明](docs/Linux使用说明.md)

## 打开控制台

- **Windows**：双击项目根目录的 `vm-console.cmd`，或在 PowerShell 运行 `.\vm-console.cmd`。
- **Linux**：在项目根目录运行 `sh ./vm-console.sh`。
- **Python 命令**：运行 `python scripts/dpctl.py console`。若系统的 Python 3 命令叫 `python3`，使用 `python3 scripts/dpctl.py console`。

控制台打开后，点工具栏的「启动」并选择机型，即可启动整机。

## 在固件里调试 MiniApp

1.6.0 新增「小程序开发」。首次使用时先让所选机型正常启动到首页，再关机，点「小程序开发」→「创建开发快照」。此后从快照启动，修改代码时整机可以一直开着。

- 有 AMR 文件时，选「运行 AMR」→「启动并监视」。外部工具更新文件后会自动重载。
- 有源码时，选「从源码开发」→「载入计数器示例」，选择本机 `aiot-vue-cli` 1.0.32 的包目录并点「编译并启动」。点击 `Tap +1` 可检查触摸，修改 [index.vue](examples/counter/src/pages/index/index.vue) 并保存可检查重载。
- 「停止重载」保留正在运行的整机。快照模式无声音，客机改动不会写回普通状态盘。SDK 需自行准备。[操作步骤与命令行](docs/MiniApp开发.md)

## 启动方式

| 入口 | 用途 |
|---|---|
| 「启动」 | 默认整机模式，也可运行 `python scripts/dpctl.py up --pack s6pro`。 |
| 「小程序开发」 | 从整机开发快照运行 AMR 或源码，支持保存后自动重载。 |
| 「快速启动」 | 从已保存的快照恢复整机首页。 |
| 「bwrap 快速启动」 | 打开固件首页。首次使用前，先用整机模式初始化同一机型并关机。 |
| 「启动小程序」→「bwrap 内置」 | 在控制台安装并运行兼容的本地 AMR。 |
| 「小程序连开」 | 在同一个打开的 bwrap 会话中换包。 |
| 「bwrap 精简直启（实验）」 | 用配套的 Debian 内核和 initramfs 跳过辅助机常规引导。 |

关闭 bwrap 会话后，辅助机退出。小程序安装仅在当前会话内有效。Linux 上也可通过「外部运行时目录」启动小程序。[小程序模式详情](https://github.com/penosext/dictpen-vm/blob/b7c7cf5022110dbf537e9617fe58b60321ac0060/README.md#小程序启动模式)

### 精简直启（实验选项）

默认仍走常规 bwrap。先成功运行一次同机型的常规内置 AMR 会话并退出。再从同一 Debian 辅助盘的 `/boot` 导出版本配套的 `vmlinuz-*-amd64` 和 `initrd.img-*-amd64`，放进同一目录。可在 Linux 上只读挂载辅助盘的根分区后复制文件。

控制台选择「启动小程序」→「bwrap 精简直启（实验）」，依次选择机型、AMR 和内核目录。CLI 示例：

```sh
python scripts/dpctl.py up --mode bwrap --pack s6pro --amr packs/s6pro/patches/presetpkgs/8001650599023931.amr --direct-init vm/bwrap/cold-init-s6
```

## 文档

- [使用手册](docs/使用手册.md) · [固件包开发教程](docs/固件包开发教程.md) · [插件模型](docs/插件模型.md)
- [界面设计](docs/界面设计.md) · [界面文案规范](docs/界面文案规范.md)
- [固件能力盘点](docs/固件能力盘点.md) · [原 README 的技术记录](https://github.com/penosext/dictpen-vm/blob/b7c7cf5022110dbf537e9617fe58b60321ac0060/README.md)
- [多项目同机使用（端口隔离与状态目录隔离）](docs/多项目同机使用.md)

## 已知问题排查

参见 [疑难排查](docs/疑难排查.md)，或查阅 [原 README 的排障记录](https://github.com/penosext/dictpen-vm/blob/b7c7cf5022110dbf537e9617fe58b60321ac0060/README.md#已知问题排查)。

## 版权与免责

镜像版权归网易有道所有，仅供个人学习、技术研究使用，禁止商用；下载后请遵守
[dictpen-rootfs 仓库](https://github.com/lbdl0030/dictpen-rootfs)的免责声明。
