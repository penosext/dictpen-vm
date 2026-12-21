"""控制台文案（U1.2：一条用户可见消息 = 一个常量或一个函数；措辞不改）。

命名规则见 vmgui/tests/test_texts_naming.py：
- 常量：<区域>_<对象>_<角色>，区域取 TB/TIP/DLG/EMPTY/STATUS/FILE/MACHINE/BT/SND/CMD/ERR。
- 函数：<区域>_<对象>_<动作>，参数用业务名，docstring 一行写单位与类型。
"""

# ---- TB：工具条与顶部标签页 ----

TB_CONSOLE_LABEL = '控制台'

TB_START_BTN = '启动'
TB_BWRAP_BTN = 'bwrap 启动'
STATUS_BWRAP_STARTING_LOG = '正在准备 bwrap 运行环境，首次启动需下载依赖'
STATUS_BWRAP_FAILED_LOG = 'bwrap 启动失败'
STATUS_BWRAP_CLOSED_LOG = 'bwrap 会话已结束'
STATUS_BWRAP_STOPPING_STATE = '正在结束 bwrap 会话'
TB_BWRAP_STOP_BTN = '结束会话'
STATUS_BWRAP_EMPTY_LOG = '已安装的固件包尚未声明 bwrap 支持'
TB_MINIAPP_BTN = '启动小程序…'
TB_MINIAPP_REUSE_BTN = '小程序连开…'
DLG_MINIAPP_PACK_LABEL = '选择小程序运行的固件包'
DLG_MINIAPP_MODE_LABEL = '选择小程序启动方式'
DLG_MINIAPP_BUILTIN_LABEL = 'bwrap 内置'
DLG_MINIAPP_DIRECT_LABEL = 'bwrap 精简直启（实验）'
DLG_BWRAP_DIRECT_TITLE = '选择 Debian 内核和 initramfs 所在目录'
DLG_MINIAPP_REUSE_LABEL = 'bwrap 内置（复用会话）'
TB_BWRAP_OPEN_BTN = '打开另一个小程序文件'
DLG_MINIAPP_EXTERNAL_LABEL = '外部运行时目录'
DLG_BWRAP_AMR_PACK_LABEL = '请选择与小程序文件匹配的固件包。'
DLG_MINIAPP_LINUX_BODY = '外部运行时目录需要 Linux 宿主。Windows 可选择「bwrap 内置」。'
DLG_MINIAPP_RUNTIME_TITLE = '选择所选固件包的小程序运行时目录'
DLG_MINIAPP_FILE_TITLE = '选择要启动的小程序文件'
DLG_MINIAPP_FILE_FILTER_LABEL = '词典笔小程序 (*.amr *.AMR)'
STATUS_MINIAPP_STARTING_LOG = '正在启动小程序'
STATUS_MINIAPP_STARTED_LOG = '小程序启动脚本已完成'
STATUS_MINIAPP_FAILED_LOG = '小程序启动失败'

TB_FAST_BTN = '快速启动'

TB_FAST_SAVE_BTN = '保存快照'

TB_STOP_BTN = '关机'

TB_RESTART_BTN = '重启'

TB_SHOT_BTN = '截图'

TB_BACK_BTN = '返回'

TB_HOME_TIP = '发送实机 Home 键（返回桌面）'

TB_VOLUME_DOWN_LABEL = '音量－'

TB_VOLUME_DOWN_TIP = '发送实机音量减键'

TB_VOLUME_UP_LABEL = '音量＋'

TB_VOLUME_UP_TIP = '发送实机音量加键'

TB_FRAME_INTERVAL_LABEL = '画面间隔 —'

TB_SIDEBAR_BTN = '右侧栏 ▾'

TB_SIDEBAR_KEY_BTN = '右侧栏'

TB_SIDEBAR_CLOSED_LABEL = '右侧栏 ▸'

TB_PACK_BTN = '固件包'

TB_SCAN_BTN = '扫描翻译'

TB_ZOOM_FIT_LABEL = '适合窗口'

TB_ZOOM_BTN = '缩放 '

TB_ZOOM_FIT_BTN = '适合'

TB_FULL_FRAME_LABEL = '显示整帧'

TB_STATUS_LABEL = '正在收集状态…'

TB_PAUSE_LABEL = '暂停画面'

TB_SCAN_LABEL = '启动时预加载扫描翻译'

TB_CUT_BTN = '立即断电'

TB_FRESH_BTN = '重建状态盘…'

TB_TAB_SERIAL_LABEL = '串口'

TB_TAB_APP_LABEL = '客机应用'

TB_TAB_CMD_LABEL = '命令'

TB_TAB_FILE_LABEL = '文件'

TB_TAB_MACHINE_LABEL = '配置'

TB_TAB_BT_LABEL = '蓝牙'

TB_TAB_SOUND_LABEL = '声音'

TIP_TAB_SERIAL_TIP = '宿主串口日志；不需要虚拟机运行'

TIP_TAB_CMD_TIP = '在客机内执行命令'

TIP_TAB_FILE_TIP = '下载、上传与安装 miniapp'

TIP_TAB_MACHINE_TIP = '设置内存、vCPU 与状态盘大小；下次启动生效'

TIP_TAB_BT_TIP = '客机内的虚拟蓝牙；真实设备需 USB 直通'

TIP_TAB_SOUND_TIP = '把客机声音送到宿主；快照不含音频'


# ---- BT：蓝牙页 ----

BT_HOST_NOTE_LABEL = '客机内的虚拟蓝牙；只模拟发现，真实设备需 USB 直通'

BT_EMPTY_STATE = '还没查过 —— 按「刷新」'

BT_REFRESH_BTN = '刷新'

BT_REFRESH_TIP = '读取 hci0 状态与配对库'

BT_POWER_ON_BTN = '开'

BT_POWER_ON_TIP = 'btmgmt power on + le on（客机 hci0，不是电脑蓝牙）'

BT_POWER_OFF_BTN = '关'

BT_SCAN_BTN = '扫描 8 秒'

BT_SCAN_TIP = '扫描 8 秒，只发现模拟设备'

BT_CONNECT_BTN = '连接'

BT_CONNECT_TIP = '虚拟控制器不支持连接；真实设备需 USB 直通'

BT_DISCONNECT_BTN = '断开'

BT_DISCONNECT_TIP = '虚拟控制器不支持连接；真实设备需 USB 直通'

BT_BUSY_LABEL = '上一条命令尚未返回'

BT_VM_STOPPED_LABEL = '虚拟机未运行；蓝牙服务在客机内，启动后可查看'

BT_READING_LABEL = '读取中…'

BT_NO_CONTROLLER_LABEL = '这台没有蓝牙；这一页只对带蓝牙的机器有用'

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

SND_NO_CARD_LABEL = '客机没有声卡；要声音请用普通「启动」冷启动'

SND_MUTED_LOG = '（静音）'

SND_PLAYING_LABEL = '放测试音…'

SND_TEST_TONE_STATE = '测试音'

SND_EMPTY_STATE = '还没查过 —— 按「刷新」'

SND_REFRESH_BTN = '刷新'

SND_REFRESH_TIP = '读取声卡与音量'

SND_TEST_BTN = '播放测试音'

SND_TEST_TIP = '向客机播放 1 秒 440 Hz 测试音'

SND_MUTE_BTN = '静音'

SND_UNMUTE_BTN = '取消静音'

SND_VOLUME_LABEL = '客机音量'

SND_HOST_NOTE_LABEL = '宿主输出由系统默认播放设备决定；听不到时先检查静音与音量'

SND_VOLUME_SLIDER_TIP = '调整客机音量；松开后生效'


def snd_card_line(card_label):
    """声卡行：card_label 为卡名文本。"""
    return f'声卡 card0（{card_label}）'


def snd_volume_line(volume_pct):
    """音量行：volume_pct 为整数百分比。"""
    return f'音量 {volume_pct}%'


# ---- TIP：全局 tooltip ----

TIP_START_TIP = '冷启动当前固件包；带音频；是否预加载扫描翻译由启动前开关决定'

TIP_STOP_TIP = '请客机正常关机；超时才结束 QEMU 进程'

TIP_RESTART_TIP = '关机后按同一固件包再冷启动；不会删除状态盘'

TIP_SHOT_TIP = '通过 QMP 保存当前画面为 PNG'

TIP_FULL_FRAME_TIP = '显示整帧（含界面外的灰带）；再点回到只显示界面'

# U4e C3：标签栏两侧 chevron 的提示（放得下时不出现，所以这两句只在溢出时能看到）
TIP_TAB_SCROLL_LEFT_TIP = '向左滚动标签页'
TIP_TAB_SCROLL_RIGHT_TIP = '向右滚动标签页'

TIP_DEVICE_TIP = '选择要管理的固件包；运行期间切换会先关机'

TIP_BACK_TIP = '点击画面左上角的返回位置'

TIP_PAUSE_TIP = '暂停或继续画面；继续时补一帧'

TIP_SCAN_TIP = '下次启动时是否预加载扫描翻译'

TIP_SIDEBAR_TIP = '展开或收起右侧栏（Ctrl+B）'

TIP_FAST_TIP = '从首页快照恢复；无音频，不预加载扫描翻译'

TIP_FAST_MISSING_TIP = '当前固件包尚未创建快照'

TIP_FAST_SAVE_TIP = '虚拟机已关机时建立首页快照；无音频'

TIP_FAST_SAVE_RUNNING_TIP = '虚拟机正在运行；请先关机'

TIP_FRAME_INTERVAL_TIP = '控制台在画面到达处测量；停止时显示已停时长'

TIP_ZOOM_TIP = '缩放画面；「适合窗口」自动计算，其余固定倍率'

TIP_PACK_UNAVAILABLE_LABEL = '镜像不可用'

TIP_CUT_TIP = '直接结束虚拟机进程；未写回的数据会丢失'

TIP_FRESH_TIP = '删除并重建当前固件包的状态盘；会先尝试复制一份 .bak'

TIP_SHELL_INPUT_TIP = '例：uptime / ls /userdata / ps'

TIP_COREFILE_TIP = '把目录清单填到命令页，不自动执行'

TIP_APPS_TIP = '把落点清单填到命令页，不自动执行'

TIP_FILES_DEST_TIP = '选择宿主上的保存位置'

TIP_FILES_SOURCE_TIP = '选择要上传的宿主文件'

TIP_FILES_SPACE_TIP = '查询落点剩余空间'

TIP_AMR_PATH_TIP = '选择或粘贴 .amr 路径'

TIP_AMR_PICK_TIP = '只列出 .amr 文件'

TIP_INSTALL_TIP = '先上传文件，再在客机内安装'

TIP_BUNDLE_TIP = '收集串口日志、探针读数、最近存图与包声明'

TIP_HOST_MEMORY_TIP = '超过宿主内存四分之三时可能变慢'

TIP_GUEST_MEMORY_TIP = '客机看到的内存小于启动参数中的值'

TIP_MEMORY_FIELD_TIP = '例如 512M 或 2G；清空则使用默认值'

TIP_SMP_FIELD_TIP = '1~64；超过宿主核数可能变慢'

TIP_APPLY_TIP = '关机后重新启动；回执见命令页'

TIP_DISK_TIP = '状态盘文件与客机文件系统的容量可能不同'

TIP_DISK_FIELD_TIP = '扩容后的总大小；只增不减'

TIP_GROW_TIP = '只增不减；虚拟机停机时才能扩容'

TIP_GROW_GUEST_TIP = '在客机内扩展文件系统；虚拟机需运行'

TIP_BT_PAIRED_TIP = '客机已配对的蓝牙设备'

TIP_SYNC_KEY_TIP = '当前固件未配置该按键'


def tip_pack_line(soc_board, runtime_name):
    """设备菜单 tooltip：soc_board/runtime_name 均为文本。"""
    return f'soc {soc_board} · runtime {runtime_name} · 选它不会自己起机'


def tip_machine_field(field_label):
    """机器参数 tooltip：field_label 为字段名文本。"""
    return f'只改这一格（{field_label}），另一格不动'


# ---- DLG：对话框 ----

DLG_MAIN_TITLE = '词典笔控制台'

DLG_SAVE_TITLE = '保存快速启动快照'

DLG_SAVE_BODY = '关机后以无音频模式启动至首页并保存状态；已有快照会被覆盖。'

DLG_SAVE_PROMPT_LABEL = '将当前状态保存为快速启动快照？'

DLG_SAVE_CONFIRM_BTN = '保存快照'

DLG_CANCEL_BTN = '取消'

DLG_FRESH_TITLE = '重建状态盘'

DLG_FRESH_CONFIRM_BTN = '删除并重建'

DLG_FRESH_ABORT_TITLE = '无法备份状态盘'

DLG_FRESH_SKIP_BACKUP_BTN = '不备份，继续'


def dlg_main_title(pack):
    """主窗口标题：pack 为包名文本。"""
    return f'词典笔控制台 · {pack}'


def dlg_switch_title(target_pack):
    """切换设备标题：target_pack 为包名文本。"""
    return f'切换到 {target_pack}？'


def dlg_switch_question(current_pack, target_pack):
    """切换设备提问：current_pack/target_pack 为包名文本。"""
    return f'当前运行的固件包为 {current_pack}，是否切换至 {target_pack}？'


def dlg_switch_body(current_pack, target_pack):
    """切换设备正文：current_pack/target_pack 为包名文本。"""
    return f'将先关闭 {current_pack}，再把控制台切换至 {target_pack}；不会自动启动。\n{target_pack} 的数据留在 {target_pack} 的状态盘里。'


def dlg_switch_confirm_label(target_pack):
    """切换确认按钮：target_pack 为包名文本。"""
    return f'关闭并切换至 {target_pack}'


def dlg_fresh_question(pack):
    """重建状态盘提问：pack 为包名文本。"""
    return f'重建 {pack} 的状态盘？'


def dlg_fresh_abort_body(reason):
    """备份中止正文：reason 为失败原因文本。"""
    return f'备份状态盘失败：{reason}。\n原状态盘未改动。'


# ---- EMPTY：空态 ----

EMPTY_NO_IMAGE_TITLE = '还没有可用的固件包'

EMPTY_NO_PACKS_BODY = 'packs/ 里没有固件包。镜像不随仓库分发，请按文档放入后重新扫描。'

EMPTY_OPEN_PACKS_BTN = '打开 packs 目录'

EMPTY_RESCAN_BTN = '重新扫描'

EMPTY_MISSING_LABEL = '（未列出的文件）'

EMPTY_VM_STOPPED_TITLE = '虚拟机未运行'

EMPTY_SHOW_SERIAL_BTN = '查看上次串口输出'

EMPTY_TOUCH_BODY = '界面启动中；尚未打开触摸输入。'

EMPTY_BOOTING_BODY = '等待界面启动完成；启动时间见使用手册「启动与等待时间」。'

EMPTY_APPLOG_PLACEHOLDER = '（在客机内动态发现应用日志文件名）'

EMPTY_TAKEOVER_TITLE = 'QMP 已被另一个客户端占用'

EMPTY_TAKEOVER_BTN = '接管'

EMPTY_READONLY_BTN = '只看不动'


def empty_pack_missing_body(pack, missing):
    """缺镜像空态正文：pack 为包名，missing 为文件名单文本。"""
    return f'packs/{pack}/images/ 缺少 {missing}。\n镜像不随仓库分发，请按文档放入后重新扫描。'


def empty_target_line(pack, panel_w, panel_h):
    """空态目标行：pack 为包名文本，panel_w/panel_h 为面板像素整数。"""
    line = f'目标固件包：{pack}'
    if panel_w and panel_h:
        line += f'（画面 {panel_w}×{panel_h}）'
    return line + '；按「启动」开机。\n\n'


def empty_serial_body(serial_tail):
    """串口空态正文：serial_tail 为文本（空则显示占位）。"""
    return ('以下为宿主 vm\\serial.log 中最后一次开机的串口输出；查看不需要虚拟机运行。\n\n'
            + (serial_tail if serial_tail else '（vm\\serial.log 暂无内容）'))


def empty_waited_text(seconds, with_minutes):
    """已等时长：seconds 为整数秒，with_minutes 为是否显示分。"""
    if with_minutes:
        return f'已等 {seconds // 60}\u00a0分 {seconds % 60}\u00a0秒'
    return f'已等 {seconds}\u00a0秒'


def empty_boot_waited_text(waited_text):
    """起机等待行：waited_text 为已等时长文本。"""
    return f'界面启动中 · {waited_text}'


def empty_owner_body(owner):
    """抢占空态正文：owner 为实例持有者文本。"""
    return (f'当前持有者：{owner}。\n'
            '接管会结束持有 QMP 的进程，虚拟机不受影响；只看不动保持只读。')


# ---- STATUS：状态栏、日志与提示 ----

STATUS_UNKNOWN_LABEL = '未知'

STATUS_EMPTY_LABEL = '空'

STATUS_INTERRUPTED_STATE = '已中断'

STATUS_INTERRUPTED_LOG = '\n已中断'

STATUS_FRAME_PAUSED_STATE = '画面间隔 暂停'

STATUS_FRAME_INTERVAL_UNKNOWN_STATE = '画面间隔 —'

STATUS_FRAME_INTERVAL_STOPPED_STATE = '画面间隔 停了 '

STATUS_NO_STATE_IMAGE_STATE = '还没有状态盘'

STATUS_NO_STATE_IMAGE_BACKUP_STATE = '没有状态盘可留档'

STATUS_ACTION_STOP_LOG = '关机'

STATUS_ACTION_START_LOG = '启动'

STATUS_ACTION_FAST_START_LOG = '快速启动'

STATUS_ACTION_CUT_POWER_LOG = '立即断电'

STATUS_ACTION_SAVE_SNAPSHOT_LOG = '保存快照'

STATUS_ACTION_REBUILD_STATE_LOG = '重建状态盘'

STATUS_GUEST_NO_OUTPUT_STATE = '（客机无输出）'

STATUS_DISK_SAMPLE_MISSING_STATE = '状态盘用量暂无数据'

STATUS_PROBE_CHANNEL_UNKNOWN_STATE = '未知'

STATUS_BUNDLE_SERIAL_MISSING_STATE = '串口日志（vm\\serial.log 现在没有内容）'

STATUS_BUNDLE_PROBE_MISSING_STATE = '探针读数暂无数据'

STATUS_BUNDLE_SHOT_MISSING_STATE = '最近存图暂无数据'

STATUS_BUNDLE_PACK_UNKNOWN_LABEL = '（还不知道是哪个包）'

STATUS_BUNDLE_RUNNING_STATE = '在跑'

STATUS_BUNDLE_STOPPED_STATE = '没在跑'

STATUS_SAVE_CANCELLED_STATE = '操作已取消；现有快照未变更'

STATUS_NO_STATE_IMAGE_LOG = '没有状态盘可重建'

STATUS_FRESH_CANCELLED_STATE = '已取消重建状态盘'

STATUS_GROW_NOT_SENT_STATE = '扩容没发'

STATUS_GROW_MIB_INVALID_STATE = '要一个 MiB 的整数（比现在大）'

STATUS_PACK_UNDECIDED_STATE = '未定'

STATUS_APPS_PATH_MISSING_LOG = '· 未获取到这些应用的落点路径；请查看「客机应用」页'

STATUS_FRAME_UNAVAILABLE_STATE = '画面未连接：虚拟机未运行，或 QMP 被其他进程占用'

STATUS_FRAME_OCCUPIED_STATE = '画面未连接：被其他进程占用'

STATUS_READONLY_INPUT_STATE = '只读视图：不注入输入'

STATUS_NO_FRAME_STATE = '当前无画面；请等待首帧后再试'

STATUS_SCAN_PRELOAD_STATE = '下次冷启动将预加载扫描翻译'

STATUS_SCAN_SKIP_STATE = '下次冷启动跳过扫描翻译（快速启动始终跳过）'

STATUS_PACKS_RESCANNED_STATE = '已重新扫描 packs/'

STATUS_QMP_FREE_STATE = '没有别的实例占着 QMP'

STATUS_SHOT_SAVED_STATE = '已保存'

STATUS_SHOT_FAILED_STATE = '保存失败'

STATUS_KEY_VM_STOPPED_STATE = '虚拟机未运行；实体按键由客机处理'

STATUS_NO_PACKS_LOG = '没有可用的固件包；请按空态提示放置镜像文件'

STATUS_SELECT_PACK_LOG = '请先选择目标固件包'

STATUS_FAST_SCAN_LOG = '快速启动固定不预加载扫描翻译；「启动时启用扫描翻译」只影响下次冷启动'

STATUS_WARNING_PREFIX_LOG = '[警告] '

STATUS_TOUCH_NO_BRIDGE_STATE = '触摸输入 未打开'

STATUS_TOUCH_NO_UINPUT_STATE = '触摸输入 未打开'

STATUS_TOUCH_NODE_LABEL = '触摸节点'

STATUS_TOUCH_UNKNOWN_REASON_LABEL = '未知原因'

STATUS_NO_PACK_STATE = '无包'

STATUS_PACK_UNKNOWN_STATE = '固件包 —'

STATUS_STALE_LABEL = '（上次）'

STATUS_FRAME_UNKNOWN_LOG = '画面 —'

STATUS_DISK_UNKNOWN_LOG = '状态盘 —'

STATUS_COREFILE_UNKNOWN_LOG = 'corefile 目录 —'

STATUS_APPS_UNKNOWN_LOG = '应用 —'

STATUS_DISK_SAMPLE_MISSING_LOG = '状态盘 暂无数据'

STATUS_COREFILE_SAMPLE_MISSING_LOG = 'corefile 目录 暂无数据'

STATUS_APPS_SAMPLE_MISSING_LOG = '应用 暂无数据'

STATUS_TOUCH_UI_STARTING_STATE = '界面启动中；尚未打开触摸输入'

STATUS_TOUCH_NO_DATA_STATE = '触摸输入 暂无数据'

STATUS_TOUCH_CLOSED_STATE = '触摸输入 未打开'

STATUS_TOUCH_OPEN_STATE = '触摸输入 已打开'

STATUS_UPTIME_PREFIX_LOG = '运行 '

STATUS_PROBE_SERIAL_LOG = '探针 串口'

STATUS_PROBE_NO_OUTPUT_LOG = '探针 无输出'

STATUS_FRAME_PAUSED_LOG = '画面 暂停'

STATUS_FRAME_OFFLINE_LOG = '画面未连接'

STATUS_PACK_READING_STATE = '正在读固件包清单。'

STATUS_ZOOM_HOST_STATE = '按宿主屏缩放（1× 放不下）'

STATUS_UPTIME_MISSING_LOG = '「运行」取的是客机 uptime；暂无数据'

STATUS_STATE_UNAVAILABLE_LOG = '状态盘不可用：改动不会保留（串口里有 ### state: unavailable）'

STATUS_FRAME_NO_QMP_LOG = '拿不到帧：QMP 通了但没有画面'

STATUS_FRAME_NO_LINK_LOG = '画面未连接：尚未收到连接状态'

STATUS_RECONNECTING_STATE = '后台在自动重连，连上会自己出画面'

STATUS_RECONNECT_DISABLED_LOG = '未启用自动重连；可在配置文件中设置'

STATUS_TOUCH_UI_STARTING_LOG = '界面启动中；尚未打开触摸输入'

STATUS_TOUCH_PID_CHANGED_LOG = '触摸输入进程已更换'

STATUS_PROBE_EMPTY_LOG = '探针暂无数据；暂不判断触摸与状态盘'

STATUS_KEY_DOWN_LABEL = '音量减'

STATUS_KEY_UP_LABEL = '音量加'

STATUS_DISK_FULL_KEY_LABEL = '状态盘快满'

# U4b 1：状态栏左右两段与徽标（视觉规范 v1.1 第 4、10 条）。
STATUS_PACK_PREFIX_LABEL = '固件包'
STATUS_VM_STOPPED_STATE = '未运行'
STATUS_VM_RUNNING_STATE = '运行中'
STATUS_VM_STARTING_STATE = '启动中'
STATUS_VM_UPTIME_UNKNOWN_LABEL = '未知'
STATUS_DIAG_BADGE_LABEL = '诊断'
STATUS_DIAG_EMPTY_STATE = '诊断 暂无数据'
STATUS_QMP_TAKEOVER_TIP = '点「接管」结束占用；点「只看不动」不动它'
STATUS_DIAG_TOUCH_CLOSED_TIP = '界面已启动，但没有进程打开触摸节点'
STATUS_APPS_OK_LOG = '应用 都在'
STATUS_CROP_INVALID_SIZE_STATE = '裁剪声明无效（宽高必须大于 0），已按整帧显示'
STATUS_CROP_INVALID_OUT_STATE = '裁剪声明无效（超出帧），已按整帧显示'
STATUS_CROP_INVALID_TYPE_STATE = '裁剪声明无效（不是整数），已按整帧显示'


def status_crop_tip(frame_w, frame_h, x, y):
    """状态栏画面 tooltip：frame_w/frame_h 是整帧，x/y 是裁剪原点。"""
    return f'整帧 {frame_w}×{frame_h}，自 ({x},{y}) 裁剪'


def status_warnings_merged(n):
    """U4c D1：窄窗里 warn/bad 徽标放不下时合并成一枚；tooltip 列明细。"""
    return f'{n} 项警告'


def status_pack_item_line(pack_name):
    """状态栏左侧固件包：pack_name 为包名文本。"""
    return f'{STATUS_PACK_PREFIX_LABEL} {pack_name}'


def status_vm_running_line(token):
    """状态栏虚拟机运行：token 为已格式化时长文本。"""
    return f'{STATUS_VM_RUNNING_STATE} · {token}'


def status_vm_starting_line(waited_text):
    """状态栏虚拟机启动中：waited_text 为已等时长文本。"""
    return f'{STATUS_VM_STARTING_STATE} · {waited_text}'


def status_frame_size_line(frame_w, frame_h, stale_mark):
    """状态栏画面尺寸：frame_w/frame_h 为整数像素，stale_mark 为上次标记。"""
    return f'画面 {frame_w}×{frame_h}{stale_mark}'


def status_uptime_text(amount, unit):
    """运行时长：amount 为整数，unit 为 min/hour。"""
    return f'{amount}\u00a0分' if unit == 'min' else f'{amount}\u00a0小时'


def status_uptime_minutes(minutes):
    """状态栏 uptime：minutes 为整数分钟。"""
    return f'{minutes}\u00a0分'


def status_uptime_line(token):
    """状态栏「运行」整行：token 为已格式化时长文本。"""
    return f'{STATUS_UPTIME_PREFIX_LOG}{token}'


def status_launch_failed(exc):
    """启动 dpctl 失败：exc 为异常文本。"""
    return f'启动 dpctl 失败: {exc}'


def status_command_timeout(command, timeout_s):
    """命令超时：command 为命令文本，timeout_s 为整数秒。"""
    return f'\ndpctl {command} 超时（{timeout_s}s）'


def status_frame_interval_line(mean_ms, min_ms, max_ms):
    """取帧间隔：mean_ms/min_ms/max_ms 均为毫秒数。"""
    return f'画面间隔 {mean_ms:.0f} ms（{min_ms:.0f}~{max_ms:.0f}）'


def status_backup_failed(exc):
    """留档失败：exc 为异常文本。"""
    return f'留档失败：{exc}'


def status_backup_no_space(need_text, free_text):
    """备份空间不足：need_text/free_text 为大小文本。"""
    return f'可用空间不足（需要 {need_text}，可用 {free_text}）'


def status_backup_copy_failed(exc):
    """备份复制失败：exc 为异常文本。"""
    return f'复制失败：{exc}'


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
        return f'盘只用了 {pct}%，不必处理'
    return f'/userdisk/corefile 堆了 {core} 项，未见 core 转储（多为日志文件）；{tail}'


def status_switch_cancelled(current_pack):
    """切换取消提示：current_pack 为仍管理的包名文本。"""
    return f'操作已取消；仍管理 {current_pack}。'


def status_fresh_started(pack):
    """重建开始提示：pack 为包名文本。"""
    return f'开始重建 {pack} 的状态盘（先留档 .bak，再起机）…'


def status_stop_failed(return_code, target_pack, pending_pack):
    """关机失败：return_code 为整数 rc，target_pack/pending_pack 为包名文本。"""
    return f'关机失败；目标仍为 {target_pack}，未切换至 {pending_pack}。如需立即切换，请先使用「立即断电」。'


def status_power_action_done(action, return_code):
    """电源动作回执：action 为动作文本，return_code 为整数 rc。"""
    return f'{action}完成；详情见「命令」页。'


def status_bt_action_failed(action, return_code):
    """蓝牙动作失败：action 为动作文本，return_code 为整数 rc。"""
    return f'{action}失败；详情见命令页'


def status_snd_action_failed(action, return_code):
    """声音动作失败：action 为动作文本，return_code 为整数 rc。"""
    return f'{action}失败；详情见命令页'


def status_touch_note(reason):
    """触摸通道提示：reason 为原因文本。"""
    return f'触摸：{reason}'


def status_touch_reason(reader_pid):
    """触摸节点无人打开：reader_pid 为读者进程文本。"""
    return f'没有进程打开 {reader_pid}'


def status_apps_note(apps_bad, apps_total):
    """应用缺失提示：apps_bad/apps_total 为整数条数。"""
    return f'应用没装上：{apps_bad}/{apps_total} 条注册项在盘上没有文件 —— 列表可能丢图标、应用可能打不开'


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
    return f'画面 {frame_w}×{frame_h}{stale_mark} · {zoom_token}'


def status_panel_line(panel_w, panel_h):
    """无画面时的声明尺寸行：panel_w/panel_h 为整数像素。"""
    return f'画面 —（声明 {panel_w}×{panel_h}）'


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
    return f'有 {pack_count} 个固件包可用；请先选择（菜单已展开）'


def status_single_pack(pack_name):
    """仅一台可用：pack_name 为包名文本。"""
    return f'仅 {pack_name} 可用，已直接启动'


# ---- FILE：文件页与取证包 ----

FILE_GET_GROUP_LABEL = '从客机下载（客机 → 宿主）'

FILE_GET_REMOTE_PLACEHOLDER = '笔里的路径'

FILE_GET_LOCAL_PLACEHOLDER = '存到宿主的哪个文件'

FILE_CHOOSE_DEST_BTN = '选择…'

FILE_GET_BTN = '从客机下载'

FILE_PUT_GROUP_LABEL = '上传到客机（宿主 → 客机）'

FILE_PUT_REMOTE_PLACEHOLDER = '笔里的落点'

FILE_PUT_LOCAL_PLACEHOLDER = '要放进去的宿主文件'

FILE_CHOOSE_SOURCE_BTN = '选择…'

FILE_PUT_BTN = '上传到客机'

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
    return f'落点 {path} 剩余空间暂无数据'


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
    return f'这一行只装 {amr_suffix}，现在这个是 {basename}。别的文件要用上面那行「放进去」。'


def status_install_missing(local_path):
    """安装缺文件：local_path 为宿主路径文本。"""
    return f'本地没有这个文件：{local_path}'


def status_install_started(local_path, remote_path):
    """安装开始：local_path/remote_path 为路径文本。"""
    return f'放进去 {local_path} → {remote_path}（安装这一步没发）'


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
    return f'原内容「{cur_text}」已留在命令页，未执行'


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
             f'虚拟机：{STATUS_BUNDLE_RUNNING_STATE if running else STATUS_BUNDLE_STOPPED_STATE}\n',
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

MACHINE_IDENTITY_CHANNEL_LABEL = '（身份与热点暂无数据；通道未连接）'

MACHINE_ADAPT_MISSING_LABEL = '应用体检：探针暂无 apps 数据（不判断）'

MACHINE_ADAPT_PENDING_LABEL = '（还没做应用体检，等第一轮探针）'

MACHINE_ADAPT_CHANNEL_LABEL = '（探针暂无数据；通道未连接，不体检）'

MACHINE_ADAPT_NO_REGISTRY_BODY = '应用体检：这台没有应用注册表（/userdata/miniapp、/userdisk/secondary/miniapp、/userdisk/miniapp 三棵都找过，没有 pkg/packages.json）—— 没有可体检的对象，不判'

MACHINE_PACK_EMPTY_LABEL = '还没扫到固件包'

MACHINE_PARAMS_LABEL = '机器参数（改完要下次起机才生效）'

MACHINE_HOST_LABEL = '宿主 —'

MACHINE_MEMORY_LABEL = '内存'

MACHINE_EDIT_BTN = '保存设置'

MACHINE_APPLY_BTN = '重启现在生效'

MACHINE_DISK_GROUP_LABEL = '状态盘（/userdata 在这块盘上）'

MACHINE_DISK_NOTE_LABEL = '扩容只改状态盘文件；客机内还需扩展文件系统'

MACHINE_GROW_BTN = '扩容…'

MACHINE_GROW_GUEST_BTN = '让客机用上多出来的空间'

MACHINE_LOG_PLACEHOLDER = '（这一页的动作写在这里：改了什么、写进哪份文件、扩容的 rc、resize2fs 的回执）'

MACHINE_HOST_UNREADABLE_LABEL = '宿主内存读取失败'

MACHINE_DISK_MISMATCH_LABEL = '（差得多 —— 扩了还没用上：按下面那颗）'

MACHINE_DISK_VM_STOPPED_LABEL = '｜客机未运行，文件系统不可读'

MACHINE_DEFAULT_LABEL = '（清空＝跟着 runtime 默认）'

MACHINE_WRITE_LOG = '写进了 vm/machine.toml。下次起机才生效 —— 现在跑着那台还是旧值；要立刻生效按「重启现在生效」。'

MACHINE_DANGER_LABEL = '危险操作'

MACHINE_DANGER_BODY = '重建会删除这个固件包的状态盘；会先尝试复制一份 .bak，空间不足或复制失败就中止。'


def machine_identity_note(ap_text, sn_tail, uuid_tail):
    """身份行：ap_text/sn_tail/uuid_tail 均为文本。"""
    return f'虚拟热点：{ap_text}；设备身份：sn {sn_tail} / uuid {uuid_tail}'


def machine_adapt_ok(entry_total):
    """体检通过：entry_total 为整数条数。"""
    return f'应用体检：注册表 {entry_total} 条，app.js.bin 与注册表声明的图标逐条都在盘上'


def machine_adapt_broken(entry_total, bad_count, app_ids):
    """体检缺失：entry_total/bad_count 为整数条数，app_ids 为文本。"""
    return f'应用体检：注册表 {entry_total} 条，其中 {bad_count} 条盘上没有文件（{app_ids}）\u3000→\u3000这些在列表里可能没图标、应用可能打不开。补回来走「文件」页装对应的 .amr'


def machine_pack_line(pack_name):
    """设备菜单项：pack_name 为包名文本。"""
    return f'{pack_name}  不可用'


def machine_pack_selected(pack_name):
    """固件包按钮文字：pack_name 为包名文本。"""
    return f'固件包 {pack_name}'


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
    return f'｜客机看到 {memory_gib:.2f}\u00a0GiB'


def machine_guest_cpu_line(cpu_count):
    """客机 CPU 行：cpu_count 为整数个数。"""
    return f'｜客机看到 {cpu_count} 个'


def machine_disk_file_line(disk_mib):
    """盘文件行：disk_mib 为整数 MiB。"""
    return f'盘文件 {disk_mib}\u00a0MiB'


def machine_guest_fs_line(fs_mib):
    """客机文件系统行：fs_mib 为整数 MiB。"""
    return f'｜客机 fs {fs_mib}\u00a0MiB'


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

CMD_SHELL_PLACEHOLDER = '在这里输入客机命令 · 例：uptime'

CMD_SHELL_INPUT_PLACEHOLDER = '输入客机命令'


def cmd_command_timeout(command, timeout_s):
    """命令超时：command 为命令文本，timeout_s 为整数秒。"""
    return f'dpctl {command} 超时（{timeout_s}s）'


# ---- ERR：错误与警告 ----


def err_fresh_warning_body(location):
    """重建警告正文：location 为盘名与大小文本。"""
    return (f'将删除状态盘文件 {location}，只影响该固件包。\n'
            '/userdata 与 /userdisk 的内容会全部丢失。\n'
            '重建前会检查可用空间并复制 .bak；空间不足或复制失败会中止。')


# ---- TERM：终端面板 ----

TB_TERMINAL_BTN = '终端'

TIP_TERMINAL_TIP = '显示或隐藏终端面板（Ctrl+` 或 F12）'

TIP_TERM_PORT_OWNER_UNKNOWN_TIP = '无法确认端口归属'

TB_TERM_RECONNECT_BTN = '重新连接'

TB_TERM_EXTERNAL_BTN = '在外部终端打开'

TB_TERM_NEWWIN_BTN = '在新窗口打开'

STATUS_TERM_NO_VM_STATE = '虚拟机未运行'

STATUS_TERM_CONNECTING_STATE = '正在连接…'

STATUS_TERM_CONNECTED_STATE = '已连接'

STATUS_TERM_CLOSED_STATE = '连接已断开'

STATUS_TERM_FAILED_STATE = '连接失败'

STATUS_TERM_RECONNECTED_LOG = '—— 已重新连接 ——'

STATUS_TERM_BANNER_CLOSED_LOG = '连接已断开；终端内容仍可查看与复制'

STATUS_TERM_CLIPBOARD_LOG = '已把命令复制到剪贴板'

STATUS_TERM_EXTERNAL_FAILED_LOG = '没有可用的外部终端；命令已复制到剪贴板'

STATUS_TERM_OPENING_LOG = '正在打开外部终端…'

CMD_SHELL_CANCEL_BTN = '取消'

CMD_SHELL_RUN_BTN = '运行'


def cmd_shell_timeout_log(timeout_s):
    """命令超时：timeout_s 为超时秒数。"""
    return f'已超时（{timeout_s} 秒）'


def dlg_term_window_title(pack):
    """新窗口标题：pack 为固件包名文本。"""
    return f'终端 · {pack}'


def status_term_failed_body(kind):
    """连接失败正文：kind 为 SessionError 的类别文本。"""
    return {
        'not_running': '虚拟机未运行或终端端口不通。先启动虚拟机，再重新连接。',
        'timeout': '连接超时。虚拟机可能仍在启动，稍后重新连接。',
        'auth': 'SSH 私钥认证失败。确认 tools/ssh 下的密钥与客机一致后重新连接。',
        'host_key': 'SSH 主机密钥不兼容。重建虚拟机或换用兼容密钥后重新连接。',
        'port_conflict': 'SSH 端口被其他进程占用。先停止该进程，或改用其他端口。',
        'other': '连接失败。可重新连接，或查看详情。',
    }.get(kind, '连接失败。可重新连接，或查看详情。')


def status_term_port_conflict(port, pid, program):
    """终端面板端口冲突：port 为端口，pid 与 program 为占用者。"""
    return (f'SSH 端口 {port} 被其他进程占用（pid {pid}，{program}）。'
            f'本固件包的虚拟机无法使用它；先停止该进程，或改用其他端口。')


def status_start_port_conflict(port_label, port, pid, program):
    """启动前预检冲突：port_label 为端口类别，port/pid/program 为占用者。"""
    return (f'启动前检查失败：{port_label} 端口 {port} 被其他进程占用'
            f'（pid {pid}，{program}）。先停止该进程，或改用其他端口。')


def status_start_own_vm_running(port_label, port, pid):
    """启动前预检：port_label 为端口类别，port 为端口，pid 为占用者。"""
    return (f'启动前检查：{port_label} 端口 {port} 正被本项目的虚拟机占用'
            f'（pid {pid}）。请使用「关机」或「立即断电」，然后再启动。')


def status_term_port_conflict_foreign_qemu(port, pid):
    """终端面板外来 QEMU 冲突：port 为端口，pid 为占用 QEMU。"""
    return (f'有不是由本项目启动的 QEMU 占用了 SSH 端口 {port}（pid {pid}）。'
            f'本固件包的虚拟机无法使用它；先关闭那个 QEMU，或改用其他端口。')


def status_term_boot_waiting(seconds):
    """客机启动等待：seconds 为已等秒数。"""
    return f'客机启动中，等待 SSH 就绪（已等 {seconds} 秒）'


def status_foreign_qemu_tip(n, pids):
    """外来 QEMU 提示：n 为个数，pids 为 pid 列表文本。"""
    return f'另有 {n} 个不属于本项目的 QEMU 进程（pid {pids}），已忽略；关机不会影响它们。'
