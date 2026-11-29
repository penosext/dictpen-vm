"""控制台文案（U1.2：一条用户可见消息 = 一个常量或一个函数；措辞不改）。

命名规则见 vmgui/tests/test_texts_naming.py：
- 常量：<区域>_<对象>_<角色>，区域取 TB/TIP/DLG/EMPTY/STATUS/FILE/MACHINE/BT/SND/CMD/ERR。
- 函数：<区域>_<对象>_<动作>，参数用业务名，docstring 一行写单位与类型。
"""

# ---- TB：工具条与顶部标签页 ----

TB_CONSOLE_LABEL = '控制台'

TB_START_BTN = '启动'

TB_FAST_BTN = '快速启动'

TB_FAST_SAVE_BTN = '保存快照'

TB_STOP_BTN = '关机'

TB_RESTART_BTN = '重启'

TB_SHOT_BTN = '截图'

TB_ESCAPE_BTN = '左上角返回'

TB_HOME_TIP = '发送实机 Home 键（返回桌面）'

TB_VOLUME_DOWN_LABEL = '音量－'

TB_VOLUME_DOWN_TIP = '发送实机音量减键'

TB_VOLUME_UP_LABEL = '音量＋'

TB_VOLUME_UP_TIP = '发送实机音量加键'

TB_RATE_LABEL = '取帧 —'

TB_DRAWER_BTN = '抽屉 ▾'

TB_DRAWER_KEY_BTN = '抽屉'

TB_DRAWER_CLOSED_LABEL = '抽屉 ▸'

TB_DEVICE_BTN = '设备'

TB_SCAN_BTN = '扫描翻译'

TB_ZOOM_FIT_LABEL = '适合窗口'

TB_ZOOM_BTN = '缩放 '

TB_ZOOM_FIT_BTN = '适合'

TB_STATUS_LABEL = '正在收集状态…'

TB_PAUSE_LABEL = '暂停画面'

TB_SCAN_LABEL = '启动时启用扫描翻译'

TB_CUT_BTN = '立即断电'

TB_FRESH_BTN = '重建状态盘…'

TB_TAB_SERIAL_LABEL = '串口'

TB_TAB_APP_LABEL = 'guest 应用'

TB_TAB_CMD_LABEL = '命令'

TB_TAB_FILE_LABEL = '文件'

TB_TAB_MACHINE_LABEL = '配置'

TB_TAB_BT_LABEL = '蓝牙'

TB_TAB_SOUND_LABEL = '声音'

TIP_TAB_SERIAL_TIP = '宿主 vm\\serial.log —— 不需要 VM 在跑（决策 #7）'

TIP_TAB_CMD_TIP = '在笔里直接跑命令（走 SSH，不占 QMP）'

TIP_TAB_FILE_TIP = '取出来 / 放进去 / 装 miniapp（sftp 通道，文件名带空格也安全）'

TIP_TAB_MACHINE_TIP = '这台虚拟机给多少内存 / 几个 vCPU / 多大一块盘（改的都是**下次起机**的事，跑着改不了）'

TIP_TAB_BT_TIP = '客机内的虚拟蓝牙（不是电脑蓝牙；连不到真实设备，需 USB 直通）'

TIP_TAB_SOUND_TIP = '把客机的声音送到宿主；快速启动的快照不含音频'


# ---- BT：蓝牙页 ----

BT_HOST_NOTE_LABEL = '客机内的虚拟蓝牙，不是电脑蓝牙：当前只模拟发现，连不到真实耳机/音箱；真实设备需要把 USB 蓝牙适配器直通给虚拟机。'

BT_EMPTY_STATE = '还没查过 —— 按「刷新」'

BT_REFRESH_BTN = '刷新'

BT_REFRESH_TIP = '读 hci0 状态与配对库（走 guest shell，不占 QMP）'

BT_POWER_ON_BTN = '开'

BT_POWER_ON_TIP = 'btmgmt power on + le on（客机 hci0，不是电脑蓝牙）'

BT_POWER_OFF_BTN = '关'

BT_SCAN_BTN = '扫描 8 秒'

BT_SCAN_TIP = 'btmgmt --timeout 8 find（不依赖 bluetoothd；只发现模拟设备）'

BT_CONNECT_BTN = '连接'

BT_CONNECT_TIP = '虚拟控制器没有实现连接；真实设备需 USB 蓝牙直通'

BT_DISCONNECT_BTN = '断开'

BT_DISCONNECT_TIP = '虚拟控制器没有实现连接；真实设备需 USB 蓝牙直通'

BT_BUSY_LABEL = '上一条命令尚未返回'

BT_VM_STOPPED_LABEL = '虚拟机未运行；蓝牙服务在客机内，启动后可查看'

BT_READING_LABEL = '读取中…'

BT_NO_CONTROLLER_LABEL = '这台没有蓝牙：客机里没有 hci0 —— 这一页只对带 BT 的机器有用'

BT_POWERED_ON_LABEL = '已开'

BT_POWERED_OFF_LABEL = '没开'

BT_POWER_UNKNOWN_LABEL = '状态未知'

BT_POWER_OFF_HINT_LABEL = '（控制器未开启；请先按「开」）'

BT_SELECT_DEVICE_LABEL = '先在列表里选一台'

BT_LINK_UNSUPPORTED_LABEL = '虚拟控制器没有实现连接；真实耳机/音箱需要 USB 蓝牙适配器直通'


def bt_controller_line(controller_suffix, power_state):
    """蓝牙控制器行：controller_suffix 为文本，power_state 为开关状态文本。"""
    return f'客机虚拟控制器 hci0{controller_suffix} · {power_state}'


def bt_paired_line(device_count):
    """配对库计数：device_count 为整数台数。"""
    return f' · 配对库 {device_count} 台'


# ---- SND：声音页 ----

SND_INTERRUPTED_LOG = '上一条已中断'

SND_VM_STOPPED_LABEL = '虚拟机未运行；音频服务在客机内，启动后可查看'

SND_READING_LABEL = '读取中…'

SND_NO_CARD_LABEL = '客机没有声卡：快速启动的快照不含音频，或起机时用了 --no-audio。要声音请用普通「启动」冷启动。'

SND_MUTED_LOG = '（静音）'

SND_PLAYING_LABEL = '放测试音…'

SND_TEST_TONE_STATE = '测试音'

SND_EMPTY_STATE = '还没查过 —— 按「刷新」'

SND_REFRESH_BTN = '刷新'

SND_REFRESH_TIP = '读声卡与音量（amixer；不占 QMP）'

SND_TEST_BTN = '测一下'

SND_TEST_TIP = '把 1 秒 440 Hz 放进客机再播 —— 宿主喇叭应该听到一声嘀；播放中选其他操作会中断它'

SND_MUTE_BTN = '静音'

SND_UNMUTE_BTN = '取消静音'

SND_VOLUME_LABEL = '客机音量'

SND_HOST_NOTE_LABEL = '宿主输出由系统默认播放设备决定：听不到先查它是否静音或音量为 0（Windows 声音设置 / Linux pactl、wpctl）。'

SND_VOLUME_SLIDER_TIP = '松手发一次 amixer sset（QEMU USB Audio 内部是 0~256 档）'


def snd_card_line(card_label):
    """声卡行：card_label 为卡名文本。"""
    return f'声卡 card0（{card_label}）'


def snd_volume_line(volume_pct):
    """音量行：volume_pct 为整数百分比。"""
    return f'音量 {volume_pct}%'


# ---- TIP：全局 tooltip ----

TIP_START_TIP = 'dpctl up --pack <名> --display none（控制台自己占 QMP）；起的是工具条「设备」那颗上选着的这台'

TIP_STOP_TIP = 'dpctl down（先请 guest poweroff，超时才收进程）'

TIP_RESTART_TIP = '关机后立刻按同包再起一次（不抹状态盘）'

TIP_SHOT_TIP = '通过 QMP 获取 PNG 截图（比 PPM 小 8.6 倍）'

TIP_DEVICE_TIP = '选择控制台要管理的设备；选择后不会自动启动，请按「启动」。\n缺少镜像的设备灰显且不可选；虚拟机运行期间不可切换（各设备使用独立状态盘与端口），确认框提供「关闭并切换」。'

TIP_BACK_TIP = '按面板比例点击左上角返回位置；用于没有返回控件的拦截页（键盘 Esc/Backspace 无效）'

TIP_PAUSE_TIP = '停下来看一帧；再按一次继续（继续时会立刻补一帧）'

TIP_SCAN_TIP = '下次「启动」时是否让客机预加载「查词翻译」的扫描页；关掉能更快到首页（约 2 秒）。「快速启动」固定不预加载，不受此开关影响。'

TIP_DRAWER_TIP = '展开/收起右侧（Tab）'

TIP_FAST_TIP = '从快照恢复上次首页状态（约 6 秒；快照不包含音频）'

TIP_FAST_MISSING_TIP = '当前机型尚未创建快照；请先使用「保存快照」'

TIP_FAST_SAVE_TIP = '关机后保存当前状态为快速启动快照（约 1.5 分钟；不包含音频）'

TIP_FAST_SAVE_RUNNING_TIP = '虚拟机正在运行；请先关机再保存快照'

TIP_RATE_TIP = '控制台自己在帧到达处量的间隔（200 ms 是我们请求的节奏，不是承诺）。\n取帧 停了 N —— 这段时间**一帧都没收到**，说的是控制台这一侧收没收到，不等于客机卡住；要看机器，读状态栏和抽屉。\n取帧 暂停 —— 你按的那个开关，不算故障。'

TIP_ZOOM_TIP = '画面缩放：「适合窗口」跟着分辨率自动算，其余是锁定的固定倍率'

TIP_PACK_UNAVAILABLE_LABEL = '镜像不可用'

TIP_CUT_TIP = '不请 guest 关机，直接收 QEMU 进程 —— 相当于拔插头，笔里没写回的东西会丢。日常请用工具条上的「关机」。'

TIP_FRESH_TIP = '把这一台的状态盘（/userdata + /userdisk）抹掉重建 —— 不可逆；会自动先复制一份 .bak 留档。需先关机。'

TIP_SHELL_INPUT_TIP = '例：uptime / ls /userdata / ps  （回车执行）'

TIP_COREFILE_TIP = '把 `ls -l /userdisk/corefile | head -40` 填到下面那格，**不自动执行**。\n这一档数的是目录条目，不是 core 转储（a6pro 实测 750 项里 core 0 个）—— 看一眼就知道。'

TIP_APPS_TIP = '把 `ls -ld <落点…>` 填到下面那格，**不自动执行**。\n回 `No such file or directory` 的那些，就是注册表里列着、盘上却没文件的应用 ——\n它们在列表里没图标、点开黑屏。补回来走「文件」页装对应的 .amr（预设包在\n`/oem/secondary/etc/miniapp/resources/presetpkgs/`）。'

TIP_FILES_DEST_TIP = '挑一个宿主上要存到哪（文件对话框）'

TIP_FILES_SOURCE_TIP = '挑一个宿主上要放进去的文件；选完会自动填好落点'

TIP_FILES_SPACE_TIP = '问一次落点那个盘还剩多少（走 SSH，不占 QMP）'

TIP_AMR_PATH_TIP = '也可以用下面那颗「选 .amr…」挑；这一格允许自己粘路径'

TIP_AMR_PICK_TIP = '只列 `.amr`；选完这里会写明落到笔里的哪个路径'

TIP_INSTALL_TIP = '两步连着做：先把文件放进 `/userdata/<原名>`（**覆盖前自动留档**），成功了再在笔里跑 `miniapp_cli install /userdata/<原名>`。\n回执（命令、rc、输出尾巴）写在下面那格里。⚠ `miniapp_cli` 在不在 PATH 本仓没实测过 —— 不在就照原样把 guest 的回执给你，控制台不替它猜路径。'

TIP_BUNDLE_TIP = '把串口尾、探针读数、最近一张存图、包声明收成一个目录（只读；不含设备身份/license/状态盘）'

TIP_HOST_MEMORY_TIP = '给到宿主内存四分之三以上，起得来也会卡（TCG 全在软件里跑）'

TIP_GUEST_MEMORY_TIP = '客机看到的那个数**永远小于** `-m`（内核与保留页要吃掉一截），所以这一格叫「客机看到」，不叫「当前内存」'

TIP_MEMORY_FIELD_TIP = '写成 `512M` / `2G` 这样；清空＝跟着 runtime 默认'

TIP_SMP_FIELD_TIP = '1~64；TCG 下一个 vCPU 是一条线程，超过宿主核数只会更慢'

TIP_APPLY_TIP = '就是工具条那两步（关机 → 启动），回执写在「命令」页；起机要 3~6 分钟。没改参数时按它没有意义。'

TIP_DISK_TIP = '`/userdata`、`/userdisk` 都在这块盘上（实测：同一份 ext4，`/state` 挂根、另两个挂子目录）。\n盘文件＝宿主上那份 .img；客机 fs＝`df` 看到的。\n两个数本来就差着一截（ext4 元数据），差得**多**才是扩了盘没跑 `resize2fs`。'

TIP_DISK_FIELD_TIP = '要扩到的总大小（**只许变大**）；比现在小会被拒绝'

TIP_GROW_TIP = '`qemu-img resize`。**VM 停着才做**（跑着换 raw 文件的底＝撕裂）；只增不减 —— 要变小只有「重建状态盘」那条路（会丢数据）'

TIP_GROW_GUEST_TIP = '在客机里跑 `resize2fs /dev/vdb`（在线扩，**要 VM 在跑**）。\n刚建好的盘、没扩过 → 按它也只是原样回来，不会弄坏数据。'

TIP_BT_PAIRED_TIP = '客机配对库里的设备；虚拟控制器没有实现连接（真实设备需 USB 直通）'

TIP_VOLUME_SLIDER_TIP = '松手发一次 amixer sset（QEMU USB Audio 内部是 0~256 档）'

TIP_SYNC_KEY_TIP = '当前固件未配置该按键（packs/<名>/patches/vm-keys.env）'


def tip_pack_line(soc_board, runtime_name):
    """设备菜单 tooltip：soc_board/runtime_name 均为文本。"""
    return f'soc {soc_board} · runtime {runtime_name} · 选它不会自己起机'


def tip_machine_field(field_label):
    """机器参数 tooltip：field_label 为字段名文本。"""
    return f'只改这一格（{field_label}），另一格不动'


# ---- DLG：对话框 ----

DLG_MAIN_TITLE = '词典笔控制台'

DLG_SWITCH_TITLE = '切换设备'

DLG_SAVE_TITLE = '保存快速启动快照'

DLG_SAVE_BODY = '流程：关机 → 以无音频模式启动至首页 → 保存虚拟机状态，预计约 1.5 分钟。\n已有快照将被覆盖。普通「启动」仍为带音频的冷启动。'

DLG_SAVE_PROMPT_LABEL = '将当前状态保存为快速启动快照？'

DLG_SAVE_CONFIRM_BTN = '保存快照'

DLG_CANCEL_BTN = '取消'

DLG_FRESH_TITLE = '重建状态盘'

DLG_FRESH_CONFIRM_BTN = '重建'


def dlg_main_title(pack):
    """主窗口标题：pack 为包名文本。"""
    return f'词典笔控制台 · {pack}'


def dlg_switch_question(current_pack, target_pack):
    """切换设备提问：current_pack/target_pack 为包名文本。"""
    return f'当前运行设备为 {current_pack}，是否切换至 {target_pack}？'


def dlg_switch_body(current_pack, target_pack):
    """切换设备正文：current_pack/target_pack 为包名文本。"""
    return f'将先关闭 {current_pack}（约 10–40 秒），再将控制台目标切换为 {target_pack}。\n不会自动启动；请按「启动」。\n两台设备的状态盘、面板尺寸与镜像相互独立，不能同时管理。'


def dlg_switch_confirm_label(target_pack):
    """切换确认按钮：target_pack 为包名文本。"""
    return f'关闭并切换至 {target_pack}'


def dlg_fresh_question(pack):
    """重建状态盘提问：pack 为包名文本。"""
    return f'重建 {pack} 的状态盘？'


def dlg_fresh_warning_body(pack, location, backup_name):
    """重建状态盘警告：pack/backup_name 为文本，location 为盘名与大小文本。"""
    return f'这会把这一台（{pack}）的状态盘 {location} 删掉重建 —— 只影响这一台，\n别的包的 state-*.img 不受影响。\n\n盘上的东西（/userdata 的配置与已下载内容、/userdisk 的应用与档案）会全部丢失，\n不可恢复。重建前会自动复制一份 {backup_name}.bak 留档。'


# ---- EMPTY：空态 ----

EMPTY_NO_IMAGE_TITLE = '还没有可用的固件'

EMPTY_NO_PACKS_BODY = '`packs/` 里一个固件包都没有。镜像不在代码包里（版权归网易有道）。\n跑 `dpctl packs` 会列出要放哪几个文件；或按 `docs/固件包开发教程.md` §2 复制一个同族包改路径。'

EMPTY_OPEN_PACKS_BTN = '打开 packs 目录'

EMPTY_RESCAN_BTN = '重新扫描'

EMPTY_MISSING_LABEL = '（未列出的文件）'

EMPTY_VM_STOPPED_TITLE = '虚拟机未运行'

EMPTY_SHOW_SERIAL_BTN = '查看上次串口输出'

EMPTY_TOUCH_BODY = '触摸桥已经在跑（`readers` 里有 `perl`），但还没有合成器或笔的 UI 打开触摸节点。\n实测（x6pro）约 3 分钟接上 —— 这段时间**不算故障**，灯不报错。'

EMPTY_FIRST_BOOT_BODY = '正在解预设包到 /userdisk，纯软件模拟下就是这么慢。\n这段时间界面一直是「正在初始化配置」，还会自己重启一次 —— 都是正常的。\n判据：homeModeIconShow ✓ / systemEnvCustomPresetAppInstalled ✗\n（§5 第 2 条：**不做进度条**；pid 变化期间不显示「崩溃/掉线」。）'

EMPTY_APPLOG_PLACEHOLDER = '（第二片：在 guest 里 `ls /userdata/applog/` 动态发现文件名）'

EMPTY_TAKEOVER_TITLE = '另一个实例正在显示画面'

EMPTY_TAKEOVER_BTN = '接管'

EMPTY_READONLY_BTN = '只看不动'


def empty_pack_missing_body(pack, missing):
    """缺镜像空态正文：pack 为包名，missing 为文件名单文本。"""
    return f'`packs/{pack}/images/` 里缺 {missing}。镜像不在代码包里（版权归网易有道）。'


def empty_target_line(pack, panel_w, panel_h):
    """空态目标行：pack 为包名文本，panel_w/panel_h 为面板像素整数。"""
    line = f'目标设备：{pack}'
    if panel_w and panel_h:
        line += f'（面板 {panel_w}×{panel_h}）'
    return line + '；按「启动」开机。\n\n'


def empty_serial_body(serial_tail):
    """串口空态正文：serial_tail 为文本（空则显示占位）。"""
    return ('以下为宿主 `vm\\serial.log` 中最后一次开机的串口输出；查看不需要虚拟机运行。\n\n'
            + (serial_tail if serial_tail else '（vm\\serial.log 暂无内容）'))


def empty_waited_text(seconds, with_minutes):
    """已等时长：seconds 为整数秒，with_minutes 为是否显示分。"""
    if with_minutes:
        return f'已等 {seconds // 60} 分 {seconds % 60} 秒'
    return f'已等 {seconds} 秒'


def empty_boot_waited_text(waited_text):
    """起机等待行：waited_text 为已等时长文本。"""
    return f'笔的界面还在起 · 已等 {waited_text}'


def empty_first_boot_waited_text(waited_text):
    """首启等待行：waited_text 为已等时长文本。"""
    return f'首启进行中 · {waited_text}（实测 6~7 分钟）'


def empty_owner_body(owner):
    """抢占空态正文：owner 为实例持有者文本。"""
    return f'QEMU 的 QMP 只服务一个客户端，而这个控制台要靠它抓帧和注入手势。\n当前持有者：{owner}。\n接管 = 关掉那个实例（QEMU 不受影响）；只看不动 = 保持只读，不注入任何输入。'


# ---- STATUS：状态栏、日志与提示 ----

STATUS_UNKNOWN_LABEL = '未知'

STATUS_EMPTY_LABEL = '空'

STATUS_INTERRUPTED_STATE = '已中断'

STATUS_INTERRUPTED_LOG = '\n已中断'

STATUS_RATE_PAUSED_STATE = '取帧 暂停'

STATUS_RATE_IDLE_STATE = '取帧 —'

STATUS_RATE_STOPPED_STATE = '取帧 停了 '

STATUS_NO_STATE_IMAGE_STATE = '还没有状态盘'

STATUS_NO_STATE_IMAGE_BACKUP_STATE = '没有状态盘可留档（首次启动会新建一份）'

STATUS_ACTION_STOP_LOG = '关机'

STATUS_ACTION_START_LOG = '启动'

STATUS_ACTION_FAST_START_LOG = '快速启动'

STATUS_ACTION_CUT_POWER_LOG = '立即断电'

STATUS_ACTION_SAVE_SNAPSHOT_LOG = '保存快照'

STATUS_ACTION_REBUILD_STATE_LOG = '重建状态盘'

STATUS_GUEST_NO_OUTPUT_STATE = '（guest 一个字都没回）'

STATUS_DISK_SAMPLE_MISSING_STATE = '盘用了多少这一轮没采到'

STATUS_PROBE_CHANNEL_UNKNOWN_STATE = '既不是 ssh 也不是 serial'

STATUS_BUNDLE_SERIAL_MISSING_STATE = '串口尾（vm\\serial.log 现在没有内容）'

STATUS_BUNDLE_PROBE_MISSING_STATE = '探针 values（这一轮没采到）'

STATUS_BUNDLE_SHOT_MISSING_STATE = '最近存图（还没按过「存图」）'

STATUS_BUNDLE_PACK_UNKNOWN_LABEL = '（还不知道是哪个包）'

STATUS_BUNDLE_RUNNING_STATE = '在跑'

STATUS_BUNDLE_STOPPED_STATE = '没在跑'

STATUS_SAVE_CANCELLED_STATE = '操作已取消；现有快照未变更'

STATUS_NO_STATE_IMAGE_LOG = '没有状态盘可重建（首次启动会自动新建一份）'

STATUS_FRESH_CANCELLED_STATE = '已取消重建状态盘'

STATUS_GROW_NOT_SENT_STATE = '扩容没发'

STATUS_GROW_MIB_INVALID_STATE = '要一个 MiB 的整数（比现在大）'

STATUS_PACK_UNDECIDED_STATE = '未定'

STATUS_APPS_PATH_MISSING_LOG = '· 这一轮没带回这些应用的落点路径（`installPath` 是空的），没法列 —— 直接看「guest 应用」页那几行'

STATUS_FRAME_UNAVAILABLE_STATE = '未获取到画面：虚拟机未运行，或 QMP 已被其他实例占用'

STATUS_READONLY_INPUT_STATE = '只读视图：不注入任何输入'

STATUS_NO_FRAME_STATE = '当前无画面；请等待首帧后再试'

STATUS_SCAN_PRELOAD_STATE = '下次冷启动将预加载扫描翻译'

STATUS_SCAN_SKIP_STATE = '下次冷启动跳过扫描翻译（快速启动始终跳过）'

STATUS_PACKS_RESCANNED_STATE = '已重新扫描 packs/'

STATUS_QMP_FREE_STATE = '没有别的实例占着 QMP'

STATUS_READONLY_DEGRADED_STATE = '只读视图：不注入任何输入（#16：降级只加尾注，不加形状）'

STATUS_SHOT_SAVED_STATE = '已保存'

STATUS_SHOT_FAILED_STATE = '保存失败'

STATUS_KEY_VM_STOPPED_STATE = '虚拟机未运行；实体按键由客机处理'

STATUS_NO_PACKS_LOG = '没有可用的固件包；请按空态提示放置镜像文件'

STATUS_SELECT_PACK_LOG = '请先在「设备」中选择目标机型'

STATUS_FAST_SCAN_LOG = '快速启动固定不预加载扫描翻译；「启动时启用扫描翻译」只影响下次冷启动'

STATUS_WARNING_PREFIX_LOG = '[警告] '

STATUS_TOUCH_NO_BRIDGE_STATE = '触摸桥未运行'

STATUS_TOUCH_NO_UINPUT_STATE = '触摸桥没造出 /dev/uinput 节点'

STATUS_TOUCH_NODE_LABEL = '触摸节点'

STATUS_TOUCH_UNKNOWN_REASON_LABEL = '未知原因'

STATUS_NO_PACK_STATE = '无包'

STATUS_PACK_UNKNOWN_STATE = '固件包 —'

STATUS_STALE_LABEL = '（上次）'

STATUS_FRAME_UNKNOWN_LOG = '帧 —'

STATUS_DISK_UNKNOWN_LOG = '状态盘 —'

STATUS_COREFILE_UNKNOWN_LOG = 'corefile 目录 —'

STATUS_APPS_UNKNOWN_LOG = '应用 —'

STATUS_DISK_SAMPLE_MISSING_LOG = '状态盘 未知'

STATUS_COREFILE_SAMPLE_MISSING_LOG = 'corefile 目录 未知'

STATUS_APPS_SAMPLE_MISSING_LOG = '应用 未知'

STATUS_TOUCH_STARTING_LOG = '触摸 起…'

STATUS_TOUCH_UNKNOWN_LOG = '触摸 未知'

STATUS_TOUCH_NO_READER_LOG = '触摸 无人'

STATUS_TOUCH_NO_CHANNEL_LOG = '触摸 —'

STATUS_UPTIME_PREFIX_LOG = '运行 '

STATUS_PROBE_SERIAL_LOG = '探针 串口'

STATUS_PROBE_NO_OUTPUT_LOG = '探针 无输出'

STATUS_FRAME_PAUSED_LOG = '画面 暂停'

STATUS_FRAME_OFFLINE_LOG = '画面 未连上'

STATUS_PACK_READING_STATE = '正在读固件包清单。'

STATUS_ZOOM_HOST_STATE = '按宿主屏缩放（1× 放不下）'

STATUS_UPTIME_MISSING_LOG = "「运行」那一格取的是**客机的 uptime**，这一轮探针没采到它 —— 不是 0，也别当成刚开机。想自己确认：「命令」页跑 cut -d' ' -f1 /proc/uptime"

STATUS_FAULT_SUFFIX_LOG = '\u3000(故障)'

STATUS_DEGRADED_SUFFIX_LOG = '\u3000(降级)'

STATUS_STATE_UNAVAILABLE_LOG = '状态盘不可用：改动不会保留（串口里有 ### state: unavailable）'

STATUS_FRAME_NO_QMP_LOG = '拿不到帧：QMP 通了但没有画面'

STATUS_FRAME_NO_LINK_LOG = '拿不到帧：还没收到过连接状态（这一轮不下结论）'

STATUS_RECONNECTING_STATE = '后台在自动重连，连上会自己出画面'

STATUS_RECONNECT_DISABLED_LOG = '这一轮不会自己重连 —— 配置里 `connection.reconnect.enabled` 是 false（profile / config.toml / 命令行都能设，控制台里没有改它的按钮）'

STATUS_TOUCH_STARTING_DETAIL_LOG = '笔的界面还在起：触摸桥已就位，还没有合成器/ UI 打开触摸节点（实测约 3 分钟接上，不算故障）'

STATUS_TOUCH_PID_CHANGED_LOG = '触摸桥换过 pid（信息位，#25 的判据在 x6pro 上会假报，见 34-F2）'

STATUS_PROBE_EMPTY_LOG = '探针没采到值（通道在、一个键都没回来）—— 这一轮不判触摸/状态盘'

STATUS_KEY_DOWN_LABEL = '音量减'

STATUS_KEY_UP_LABEL = '音量加'

STATUS_DISK_FULL_KEY_LABEL = '状态盘快满'


def status_uptime_text(amount, unit):
    """运行时长：amount 为整数，unit 为 min/hour。"""
    return f'{amount} 分' if unit == 'min' else f'{amount} 小时'


def status_uptime_minutes(minutes):
    """状态栏 uptime：minutes 为整数分钟。"""
    return f'{minutes} 分'


def status_launch_failed(exc):
    """启动 dpctl 失败：exc 为异常文本。"""
    return f'启动 dpctl 失败: {exc}'


def status_command_timeout(command, timeout_s):
    """命令超时：command 为命令文本，timeout_s 为整数秒。"""
    return f'\ndpctl {command} 超时（{timeout_s}s）'


def status_rate_line(mean_ms, min_ms, max_ms):
    """取帧间隔：mean_ms/min_ms/max_ms 均为毫秒数。"""
    return f'取帧 {mean_ms:.0f} ms（{min_ms:.0f}~{max_ms:.0f}）'


def status_backup_failed(exc):
    """留档失败：exc 为异常文本。"""
    return f'留档失败：{exc}'


def status_backup_done(basename, size_text):
    """留档完成：basename 为文件名文本，size_text 为大小文本。"""
    return f'已留档 {basename}（{size_text}）'


def status_backup_done_note(note):
    """留档完成提示：note 为留档说明文本。"""
    return f'已留档 {note}'


def status_disk_usage_note(branch, pct=None, core=None, tail=None):
    """状态盘告警：branch 为 pct+core/pct/core/low 四档，pct 为整数百分比，core 为条目数，tail 为文本。"""
    if branch == 'pct+core':
        return f'状态盘快满：{pct}%\u3000／\u3000/userdisk/corefile 堆了 {core} 项'
    if branch == 'pct':
        return f'状态盘快满：{pct}%\u3000→\u3000要腾空间先清 /userdisk/corefile'
    if branch == 'low':
        return f'盘只用了 {pct}%，不是故障'
    return f'/userdisk/corefile 堆了 {core} 项 —— 这里面多半不是 core 转储（a6pro 实测 750 项、真 core 0 个，全是 Capframe 日志）；{tail}'


def status_switch_cancelled(current_pack):
    """切换取消提示：current_pack 为仍管理的包名文本。"""
    return f'操作已取消；仍管理 {current_pack}。'


def status_fresh_started(pack):
    """重建开始提示：pack 为包名文本。"""
    return f'开始重建 {pack} 的状态盘（先留档 .bak，再起机）…'


def status_stop_failed(return_code, target_pack, pending_pack):
    """关机失败：return_code 为整数 rc，target_pack/pending_pack 为包名文本。"""
    return f'关机失败（rc={return_code}）；目标仍为 {target_pack}，未切换至 {pending_pack}。如需立即切换，请先使用「立即断电」。'


def status_power_action_done(action, return_code):
    """电源动作回执：action 为动作文本，return_code 为整数 rc。"""
    return f'{action}：rc={return_code}。详情见「命令」。'


def status_bt_action_failed(action, return_code):
    """蓝牙动作失败：action 为动作文本，return_code 为整数 rc。"""
    return f'{action} 没成（rc={return_code}）—— 看下面那格'


def status_snd_action_failed(action, return_code):
    """声音动作失败：action 为动作文本，return_code 为整数 rc。"""
    return f'{action} 没成（rc={return_code}）—— 看下面那格'


def status_touch_note(reason):
    """触摸通道提示：reason 为原因文本。"""
    return f'触摸：{reason}'


def status_touch_reason(reader_pid):
    """触摸节点无人打开：reader_pid 为读者进程文本。"""
    return f'没人打开 {reader_pid}'


def status_touch_state(holder_name, holder_pid):
    """触摸持有者：holder_name/holder_pid 为文本。"""
    return f'触摸 {holder_name}({holder_pid})'


def status_apps_note(apps_bad, apps_total):
    """应用缺失提示：apps_bad/apps_total 为整数条数。"""
    return f'应用没装上：{apps_bad}/{apps_total} 条注册项在盘上没有文件 —— 列表丢图标、点开会黑屏'


def status_frame_note(retry_note):
    """取帧失败提示：retry_note 为重连说明文本。"""
    return f'拿不到帧：QMP 还没连上（{retry_note}）'


def status_pack_list_failed_note(packs_error):
    """固件包清单失败提示：packs_error 为错误文本。"""
    return f'读固件包清单失败：{packs_error}（空态里的「重新扫描」再试一次）'


def status_pack_list_failed_state(packs_error):
    """固件包清单失败状态：packs_error 为错误文本。"""
    return f'读固件包清单失败：{packs_error}'


def status_pack_line(frame_w, frame_h, stale_mark, zoom_token):
    """帧尺寸行：frame_w/frame_h 为整数像素，stale_mark/zoom_token 为文本。"""
    return f'帧 {frame_w}×{frame_h}{stale_mark} · {zoom_token}'


def status_panel_line(panel_w, panel_h):
    """面板尺寸行：panel_w/panel_h 为整数像素。"""
    return f'面板 {panel_w}×{panel_h}'


def status_disk_line(pct):
    """状态盘占用：pct 为整数百分比。"""
    return f'状态盘 {pct}%'


def status_corefile_line(core_count):
    """corefile 条目：core_count 为整数条数。"""
    return f'corefile 目录 {core_count} 项'


def status_apps_line(app_count):
    """应用缺失计数：app_count 为整数条数。"""
    return f'应用 {app_count} 个没装上'


def status_takeover_unknown(owner):
    """未知持有者：owner 为持有者文本。"""
    return f'不认识这个持有者：{owner}'


def status_takeover_done(owner):
    """接管完成：owner 为持有者文本。"""
    return f'已接管：收掉 {owner}（QEMU 不受影响）'


def status_shot_result(result_text, dest):
    """截图结果：result_text/dest 为文本。"""
    return f'截图{result_text}: {dest}'


def status_shot_requested(relpath):
    """截图请求：relpath 为相对路径文本。"""
    return f'截图请求已提交 → {relpath}'


def status_escape_clicked(panel_x, panel_y):
    """返回键点击：panel_x/panel_y 为整数面板坐标。"""
    return f'已点击左上角返回位置（面板坐标 {panel_x},{panel_y}）'


def status_key_unconfigured(key_label):
    """按键未配置：key_label 为按键名文本。"""
    return f'当前固件未配置 {key_label} 键'


def status_pack_count(pack_count):
    """可用设备数：pack_count 为整数台数。"""
    return f'有 {pack_count} 台可用；请先在「设备」中选择（菜单已展开）'


def status_single_pack(pack_name):
    """仅一台可用：pack_name 为包名文本。"""
    return f'仅 {pack_name} 可用，已直接启动'


# ---- FILE：文件页与取证包 ----

FILE_GET_GROUP_LABEL = '取回来（笔 → 宿主）'

FILE_GET_REMOTE_PLACEHOLDER = '笔里的路径'

FILE_GET_LOCAL_PLACEHOLDER = '存到宿主的哪个文件'

FILE_CHOOSE_DEST_BTN = '选择…'

FILE_GET_BTN = '取回来'

FILE_PUT_GROUP_LABEL = '放进去（宿主 → 笔）'

FILE_PUT_REMOTE_PLACEHOLDER = '笔里的落点'

FILE_PUT_LOCAL_PLACEHOLDER = '要放进去的宿主文件'

FILE_CHOOSE_SOURCE_BTN = '选择…'

FILE_PUT_BTN = '放进去'

FILE_SPACE_BTN = '看剩余'

FILE_AMR_GROUP_LABEL = '装 miniapp（.amr）'

FILE_AMR_LOCAL_PLACEHOLDER = '宿主上的 .amr 文件'

FILE_AMR_PICK_BTN = '选 .amr…'

FILE_AMR_TARGET_LABEL = '落点 —（还没选文件）'

FILE_INSTALL_BTN = '推进去并安装'

FILE_BUNDLE_BTN = '导出取证包…'

FILE_LOG_PLACEHOLDER = '（取 / 放 / 装 的结果都写在这里：命令、路径、rc、字节数、留档说明）'

FILE_GET_DEFAULT_LABEL = '从笔里取出来的文件'

FILE_GET_DIALOG_TITLE = '取回来的文件存到哪'

FILE_PUT_DIALOG_TITLE = '要放进笔里的文件'

FILE_AMR_DIALOG_TITLE = '要装的 miniapp（.amr）'

FILE_AMR_FILTER_STATE = 'miniapp 包 (*.amr)'

FILE_GET_EMPTY_LOG = '取回来：笔里的路径和存到哪都要填'

FILE_PUT_EMPTY_LOG = '放进去：本地文件和笔里的落点都要填'

FILE_INSTALL_EMPTY_LOG = '装 miniapp：先选一个宿主上的 .amr（也可以把路径粘进那一格）'

FILE_TRANSFER_RETRY_LOG = '\n笔里没有这个文件时装它没有意义 —— 先解决传输，再看下面那行按钮重试。'

FILE_KEEP_ORIGINAL_LOG = '原本没有同名文件'

FILE_BUNDLE_FAIL_LOG = '导出取证包失败'


def file_space_unknown(path):
    """落点剩余未知：path 为笔里路径文本。"""
    return f'落点 {path} 剩余未知（这一轮没采到）'


def file_space_known(path, size_text):
    """落点剩余空间：path/size_text 为文本。"""
    return f'落点 {path} 还剩 {size_text}'


def status_sync_amr_target(target_path):
    """miniapp 落点：target_path 为笔里路径文本。"""
    return f'落点 {target_path}'


def status_get_started(remote_path, local_path):
    """取回开始：remote_path/local_path 为路径文本。"""
    return f'取回来 {remote_path} → {local_path}'


def status_put_missing(local_path):
    """放进去缺文件：local_path 为宿主路径文本。"""
    return f'本地没有这个文件：{local_path}'


def status_put_started(local_path, remote_path):
    """放进去开始：local_path/remote_path 为路径文本。"""
    return f'放进去 {local_path} → {remote_path}'


def status_install_rejected(amr_suffix, basename):
    """安装拒绝：amr_suffix 为后缀文本，basename 为文件名文本。"""
    return f'这一行只装 `{amr_suffix}`，现在这个是 {basename}。别的文件要用上面那行「放进去」。'


def status_install_missing(local_path):
    """安装缺文件：local_path 为宿主路径文本。"""
    return f'本地没有这个文件：{local_path}'


def status_install_started(local_path, remote_path):
    """安装开始：local_path/remote_path 为路径文本。"""
    return f'放进去 {local_path} → {remote_path}（安装这一步**没发**）'


def status_install_done(size_bytes, note, tail):
    """安装回执：size_bytes 为整数字节，note/tail 为文本。"""
    return f'文件已落地 {size_bytes} B ｜ {note}\n{tail}'


def status_bundle_exported(relpath):
    """取证包导出：relpath 为相对路径文本。"""
    return f'导出取证包 → {relpath}'


def status_bundle_count(written_count, missing_count):
    """取证包数量：written_count/missing_count 均为整数件数。"""
    return f'{written_count} 件 / 缺 {missing_count} 件'


def file_look_kept(cur_text):
    """保留原输入：cur_text 为原输入文本。"""
    return f'· 上面那格原来写着「{cur_text}」（没执行，先留在这一行）'


def status_probe_header(channel):
    """probe.txt 首行：channel 为通道文本（ssh/serial）。"""
    return f'# 通道={channel}\n'


def status_bundle_pack_missing(pack):
    """缺失的包声明：pack 为包名文本。"""
    return f'包声明（packs/{pack}/pack.toml 不在）'


def status_bundle_readme(pack, created_at, running, serial_lines, written, missing):
    """取证包说明：pack/created_at 为文本，running 为布尔，serial_lines 为整数行数，written/missing 为文件名列表。"""
    lines = ['词典笔控制台 · 取证包\n',
             f'包：{pack or STATUS_BUNDLE_PACK_UNKNOWN_LABEL}\n',
             f'时间：{created_at}\n',
             f'VM：{STATUS_BUNDLE_RUNNING_STATE if running else STATUS_BUNDLE_STOPPED_STATE}\n',
             f'串口行数上限：{serial_lines}\n\n',
             '清单：\n']
    lines += [f'  {file_name}\n' for file_name in written]
    lines.append('\n缺失：\n')
    lines += ([f'  {file_name}\n' for file_name in missing] if missing
              else ['  （无）\n'])
    lines += ['\n这份包只有只读信息：串口尾、探针读数、最近一张存图、包声明。\n',
              '不包含设备身份（sn/uuid 只留尾号）、不包含 license、不包含状态盘。\n']
    return ''.join(lines)


# ---- MACHINE：配置页 ----

MACHINE_AP_UP_LABEL = '已开'

MACHINE_AP_CONFIGURED_LABEL = '配了但 hostapd 没起来'

MACHINE_AP_DISABLED_LABEL = '未开（这个包没开虚拟热点）'

MACHINE_AP_UNKNOWN_LABEL = '未知（这轮没采到）'

MACHINE_IDENTITY_MISSING_LABEL = '（还没采到身份/热点，等第一轮探针）'

MACHINE_IDENTITY_CHANNEL_LABEL = '（这一轮没采到身份/热点 —— 通道没通）'

MACHINE_ADAPT_MISSING_LABEL = '应用体检：这一轮探针没带回 `apps` 这个键（不判）'

MACHINE_ADAPT_PENDING_LABEL = '（还没做应用体检，等第一轮探针）'

MACHINE_ADAPT_CHANNEL_LABEL = '（这一轮没采到探针值 —— 通道没通，体检不判）'

MACHINE_ADAPT_NO_REGISTRY_BODY = '应用体检：这台没有应用注册表（`/userdata/miniapp`、`/userdisk/secondary/miniapp`、`/userdisk/miniapp` 三棵都找过，没有 `pkg/packages.json`）—— 没有可体检的对象，不判'

MACHINE_PACK_EMPTY_LABEL = '还没扫到固件包'

MACHINE_PARAMS_LABEL = '机器参数（改完要下次起机才生效）'

MACHINE_HOST_LABEL = '宿主 —'

MACHINE_MEMORY_LABEL = '内存'

MACHINE_EDIT_BTN = '改'

MACHINE_APPLY_BTN = '重启现在生效'

MACHINE_DISK_GROUP_LABEL = '状态盘（/userdata 在这块盘上）'

MACHINE_DISK_NOTE_LABEL = '扩容改的是 VM 状态盘；x6pro、x7、a6pro、x5pro、s6pro、s7pro 的设置页已通过 shim 跟随，其他机型逐步适配。'

MACHINE_GROW_BTN = '扩容…'

MACHINE_GROW_GUEST_BTN = '让客机用上多出来的空间'

MACHINE_LOG_PLACEHOLDER = '（这一页的动作写在这里：改了什么、写进哪份文件、扩容的 rc、resize2fs 的回执）'

MACHINE_HOST_UNREADABLE_LABEL = '宿主内存读不出'

MACHINE_DISK_MISMATCH_LABEL = '（差得多 —— 扩了还没用上：按下面那颗）'

MACHINE_DISK_VM_STOPPED_LABEL = '｜客机未运行，文件系统不可读'

MACHINE_DEFAULT_LABEL = '（清空＝跟着 runtime 默认）'

MACHINE_WRITE_LOG = '写进了 vm/machine.toml。**下次起机才生效** —— 现在跑着那台还是旧值；要立刻生效按「重启现在生效」。'


def machine_identity_note(ap_text, sn_tail, uuid_tail):
    """身份行：ap_text/sn_tail/uuid_tail 均为文本。"""
    return f'虚拟热点：{ap_text}\u3000·\u3000设备身份：sn {sn_tail} / uuid {uuid_tail}\u3000→\u3000进应用若被要求激活，这两件都可能是原因；第三把钥匙（jsapi 加载链）只能看串口/应用日志，界面不给结论。'


def machine_adapt_ok(entry_total):
    """体检通过：entry_total 为整数条数。"""
    return f'应用体检：注册表 {entry_total} 条，`app.js.bin` 与注册表声明的图标逐条都在盘上'


def machine_adapt_broken(entry_total, bad_count, app_ids):
    """体检缺失：entry_total/bad_count 为整数条数，app_ids 为文本。"""
    return f'应用体检：注册表 {entry_total} 条，其中 {bad_count} 条盘上没有文件（{app_ids}）\u3000→\u3000这些在列表里没图标、点开黑屏。补回来走「文件」页装对应的 .amr'


def machine_pack_line(pack_name):
    """设备菜单项：pack_name 为包名文本。"""
    return f'{pack_name}  不可用'


def machine_pack_selected(pack_name):
    """设备按钮文字：pack_name 为包名文本。"""
    return f'设备 {pack_name}'


def machine_apply_note(pack_name):
    """切换完成提示：pack_name 为包名文本。"""
    return f'目标已切换为 {pack_name}；按「启动」开机。'


def machine_host_line(size_text):
    """宿主内存行：size_text 为大小文本。"""
    return f'宿主 {size_text}'


def machine_cpu_line(cpu_count):
    """宿主核数行：cpu_count 为整数核数。"""
    return f' / {cpu_count} 核'


def machine_next_reading(value_text, source_text):
    """下次参数：value_text/source_text 为文本。"""
    return f'下次 {value_text}（{source_text}）'


def machine_guest_memory_line(memory_gib):
    """客机内存行：memory_gib 为浮点 GiB。"""
    return f'｜客机看到 {memory_gib:.2f} GiB'


def machine_guest_cpu_line(cpu_count):
    """客机 CPU 行：cpu_count 为整数个数。"""
    return f'｜客机看到 {cpu_count} 个'


def machine_disk_file_line(disk_mib):
    """盘文件行：disk_mib 为整数 MiB。"""
    return f'盘文件 {disk_mib} MiB'


def machine_guest_fs_line(fs_mib):
    """客机文件系统行：fs_mib 为整数 MiB。"""
    return f'｜客机 fs {fs_mib} MiB'


def machine_write_failed(field_name):
    """参数未改：field_name 为字段名文本。"""
    return f'{field_name} 没改'


def machine_write_done(field_name, chosen_text):
    """参数已写：field_name/chosen_text 为文本。"""
    return f'{field_name} → {chosen_text}'


def machine_open_packs_failed(path):
    """打开 packs 失败：path 为路径文本。"""
    return f'打不开 {path}（系统没有文件管理器或用它打开失败）'


# ---- CMD：命令页 ----

CMD_COREFILE_BTN = '看这个目录'

CMD_APPS_BTN = '看这几个应用'

CMD_BUSY_LOG = '· 上一条命令还没回来'

CMD_NO_OUTPUT_LOG = '(无输出)'

CMD_SHELL_PLACEHOLDER = '在这里输入 guest 命令，回车执行 · 例：uptime'

CMD_SHELL_INPUT_PLACEHOLDER = '输入 guest 命令，回车执行'


def cmd_command_timeout(command, timeout_s):
    """命令超时：command 为命令文本，timeout_s 为整数秒。"""
    return f'dpctl {command} 超时（{timeout_s}s）'


# ---- ERR：错误与警告 ----


def err_fresh_warning_body(pack, location, backup_name):
    """重建状态盘警告：pack/backup_name 为文本，location 为盘名与大小文本。"""
    return f'这会把这一台（{pack}）的状态盘 {location} 删掉重建 —— 只影响这一台，\n别的包的 state-*.img 不受影响。\n\n盘上的东西（/userdata 的配置与已下载内容、/userdisk 的应用与档案）会全部丢失，\n不可恢复。重建前会自动复制一份 {backup_name}.bak 留档。'
