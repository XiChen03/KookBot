# KookBot — KOOK 状态与语音点歌机器人

在 KOOK 里长期保持在线，显示「正在玩 七日世界」，并在语音频道里播放点歌。
Windows 版带有中文设置页、系统托盘、开机自启和后台 Worker。

> 这是机器人账号的状态，不是个人账号状态；不会修改你的个人资料。

## Windows 一键包

发布包在 `dist\KookBot-Windows.zip`。解压后目录里至少有：

```text
KookBot.exe              设置界面 + 后台 Worker（同一 exe）
ffmpeg.exe               点歌推流用（必须和 exe 放同目录）
.env                     配置（含当前 Token；界面修改也会写到这里）
使用说明.txt             给最终使用者的快速说明
THIRD_PARTY_NOTICES.txt  第三方组件说明
```

第一次启动会展示一次设置页；之后如果在「系统」页勾选
「启动时自动最小化到托盘」，再次启动会直接进入托盘。
再次双击 `KookBot.exe` 或点托盘图标可以重新打开设置页。

`KookBot.exe` 本身不内置 Token；Token 保存在同目录 `.env` 中。
设置页的 Token 输入框默认留空，留空保存不会覆盖已有 Token。

## 功能

- **游戏状态**：启动后通过 khl.py 连接官方 WebSocket 网关，定时调用
  `POST /api/v3/game/activity`（`data_type=1`）保持「正在玩 七日世界」。
- **游戏定时显示**：设置页「游戏」页可搜索 KOOK 官方游戏列表；支持设为默认游戏、
  多条每日定时计划（支持跨午夜），以及定时外显示/不显示默认游戏。
- **持久在线**：WebSocket 自动重连，游戏状态独立定时刷新，Worker 由 GUI 守护；
  Worker 异常退出会自动重启。
- **连接模式**：可在“连接”页选择 WebSocket（默认）或 Webhook（公网回调）；
  Webhook 支持 Verify Token、可选 Encrypt Key、端口、路由和回调地址，二者互斥。
- **真实语音点歌**：调用 KOOK 官方语音接口加入语音频道，用 FFmpeg 将音乐解码、
  Opus 编码并通过 RTP 推流，不是只发一个链接卡片。
- **QQ 音乐 + 网易云**：搜索、选版本、队列、自动切歌、暂停/继续、停止、循环、
  音量、自动退房（默认单曲循环；语音频道有人时永不退，只剩机器人时 360 秒后退出；
  计时设为 0 时永不自动退出）。
  点歌页提供「音乐账号」扫码登录，自动保存 Cookie 播放会员歌曲。
- **播放歌单**：发送 `歌单 QQ音乐/网易云歌单链接`，按歌单顺序把整个歌单加入队列播放；
  歌单最多读取 1000 首，不受单曲点歌的队列上限限制。
- **中文交互菜单**：卡片消息、按钮点歌、帮助菜单、队列菜单、管理菜单。
- **管理功能**：服务器主/管理员可清空队列、停止点歌、查看机器人/音乐状态，
  并可用 `添加管理员 @用户` / `移除管理员 @用户` 管理额外管理员；服务器主（总管理员）
  会被锁定，无法被移除。
- **Token 设置**：在设置页输入新 Token 后保存即可替换并自动重启；可读取当前值或清空。
- **管理员成员选择**：系统页的「额外管理员」旁有「选择成员」，可按服务器筛选服务器成员和 ID，
  双击或选中后即可填入，不需要手动查 ID。
- **可编辑菜单名称**：系统页可修改 KOOK 帮助卡片标题中的「KookBot」；默认 `KookBot`。
- **自动同意好友**：系统页可开启自动处理待处理好友申请；同意后自动私聊发送自定义内容。
  总览页会显示管理员昵称和待处理好友申请（昵称 + 用户 ID）。
- **中文设置页**：总览、游戏、点歌、系统、日志五个页签；托盘图标；
  启动最小化；关闭窗口到托盘；开机自启；配置保存后自动应用。
- **后台 Worker**：GUI 和机器人进程分离，关闭设置窗口不会中断点歌或在线状态。

## KOOK 文字指令

先进入语音频道，再在文字频道发送（不需要 @机器人）：

| 指令 | 说明 |
| --- | --- |
| `帮助` / `菜单` | 打开中文帮助卡片 |
| `点歌 歌名` | 自动搜索并播放（默认聚合，QQ 音乐优先） |
| `QQ点歌 歌名` / `网易点歌 歌名` | 指定音源 |
| `搜歌 歌名` | 返回候选卡片，点「点歌」选版本 |
| `歌单 QQ音乐/网易云歌单链接` | 按顺序播放整个 QQ 音乐/网易云歌单 |
| `B站 关键词` | 搜索 B站视频；每页 3 条，卡片上可翻页 |
| `搜索 关键词` | 使用 Bing 搜索；每页 3 条，卡片上可翻页 |
| `网页 链接` | 抓取网页标题、摘要、封面并发送预览卡片和打开按钮 |
| `视频 直链` | 在 KOOK 卡片里播放 MP4 等视频直链；部分站点有防盗链会失败 |
| `B站视频 BV号/链接` | 默认发送 B站视频链接卡片，由用户自己打开播放/下载；可在点歌页开启“自动转存到 KOOK” |
| `今日密码` / `三角洲密码` | 查询三角洲行动今日地图密码；支持 `今日密码 零号大坝`、`今日密码 位置`、`今日密码 刷新` |
| 自定义指令 | 设置页「自定义」里添加，发送完全相同的文字触发；每条指令一个回复 |
| `队列` | 当前歌曲和待播列表 |
| `切歌` / `下一首` / `跳过` | 切歌 |
| `暂停` / `继续` / `停止` | 播放控制 |
| `音量 0-100` | 调整音量，写入 `.env` 持久化 |
| `循环` / `循环 单曲` / `循环 列表` / `循环 关闭` | 循环模式；菜单里会显示当前循环模式 |
| `加入语音` / `离开语音` | 手动加入/离开用户所在的语音频道 |
| `状态` | 机器人、音乐、服务器状态卡片 |
| `管理` | 管理员菜单 |
| `管理员列表` | 查看总管理员/额外管理员昵称 |
| `添加管理员 @用户` / `添加@用户` | 管理员：添加额外管理员 |
| `移除管理员 @用户` / `移除@用户` | 管理员：移除额外管理员；总管理员无法移除 |
| `清空队列` | 管理员：清空待播歌曲 |

游戏显示相关的控制（搜索游戏、默认游戏、每日定时、立即刷新）**只在 Windows
设置页的「游戏」页提供**。KOOK 侧的管理菜单和状态卡片不再包含游戏控制，
也不展示游戏定时信息。

管理员包括：

- 机器人所在服务器的服务器主（自动拥有权限）；
- `.env` 中 `KOOK_ADMIN_IDS` 填写的 KOOK 用户 ID（逗号分隔）。

系统页「额外管理员」旁的「选择成员」会读取机器人所在服务器的成员列表，
可按服务器筛选，显示昵称、用户名#编号、用户 ID 和服务器；双击成员或选中后点「添加选中」，
把数字 ID 填入输入框，再点「保存并应用」。列表只包含已经加入服务器的非机器人
成员，服务器主和已有管理员会标出。

在 KOOK 文字频道中：

- `添加管理员 @用户` 或 `添加@用户`：把该用户加入额外管理员；
- `移除管理员 @用户` 或 `移除@用户`：把该用户从额外管理员移除；
- 服务器主（总管理员）被锁定，任何人发送移除指令都会收到
  `此用户为总管理员无法移除`；
- `管理员列表` 中服务器主显示昵称，额外管理员显示昵称（ID）。

## 设置页

| 页签 | 内容 |
| --- | --- |
| 总览 | 在线状态、游戏状态、当前歌曲、队列、服务器、管理员、待处理好友申请、Worker PID；立即刷新游戏、重启机器人 |
| 游戏 | 游戏状态开关、刷新间隔；搜索游戏、设为默认、每日定时计划 |
| 点歌 | 点歌开关、默认音源、音量、独自留频道退出时间、最大队列 |
| 自定义 | 自定义指令和回复，可无限添加；每条指令只有一个回复，保存在 `custom_commands.json` |
| 系统 | 开机自启、启动最小化、关闭窗口到托盘、额外管理员（可从服务器成员点选）、菜单名称、自动同意好友与私聊内容 |
| 连接 | Bot Token、连接方式（WebSocket / Webhook）、Webhook 端口、路由、Verify Token、Encrypt Key、公网回调地址 |
| 日志 | 滚动显示 Worker 日志，可打开日志目录 |

「保存并应用」把设置写入 `.env`，Worker 会在约 2 秒内重新读取。
Token 输入框留空表示保持现有 Token；填写新 Token 并保存会自动重启机器人。
菜单名称会显示为「<名称> 中文菜单」；保存后发送一次 `帮助` 生成使用新标题的卡片。
修改 QQ Music Cookie 等其它连接类配置后，点击「重启机器人」重新建立连接。
底部的「退出程序」会停止后台 Worker；只关闭窗口则按设置最小化到托盘。

开机自启写入 `HKCU\Software\Microsoft\Windows\CurrentVersion\Run`，在**当前用户
登录 Windows 后**自动运行。它不是无需登录的 Windows 服务；如果服务器重启后没有
用户登录，需要配置系统自动登录或改用 Windows 服务方案。

## 好友申请

在设置页「系统」页的「好友申请」里：

- **自动同意好友申请**：默认关闭。开启后 Worker 会定时查询
  `GET /api/v3/friend?type=request`，对收到的、非自己发出的待处理申请调用
  `POST /api/v3/friend/handle-request` 同意。
- **同意后自动私聊内容**：可填自定义内容；同意后会通过
  `POST /api/v3/direct-message/create` 向对方发送私聊。留空表示只同意好友申请，
  不发送消息。
- 内容支持换行和 KMarkdown，可用 `{nickname}` 替换为对方昵称。
- 只处理待处理申请，不会自动处理自己发出的申请；同意失败的申请下次轮询会重试。
- 自动同意开关和私聊内容都会通过 `.env` 热加载，无需重启 Worker。
- 总览页「机器人」卡会显示管理员昵称和待处理好友申请（昵称 + 用户 ID）；
  即使自动同意关闭，也会定时读取并显示申请列表。
- 平台对机器人主动私聊有消息配额，请勿滥用。

## 游戏搜索与每日定时

进入 Windows 设置页的「游戏」页：

1. 在左侧搜索框输入游戏名并点「搜索游戏」（或按回车）。
2. 搜索结果来自 KOOK 官方游戏列表：
   - 找到：绿色提示「可以显示」，下拉框里给出可选版本（含 ID 和类型）；
   - 找不到：红色提示「无法显示：请选择其他游戏」。
   机器人不会为搜不到的游戏创建自定义游戏。
3. 在选项里选中版本后：
   - 「设为默认游戏」：写入 `.env` 的 `KOOK_GAME_ID` / `KOOK_GAME_NAME`，后台自动切换；
   - 填好「每天 开始 至 结束」和「启用」，点「添加新计划」或「加入定时计划」。
4. 右侧计划列表可以选中后「更新选中」或「删除选中」。同一时间不允许两条计划重叠；
   时间段支持跨午夜（例如 22:00 至 02:00）。
   - 选中计划后，表单里的「启用」复选框会**立即**启用/停用该计划；
   - 修改时间/游戏后点「更新选中」，或者点「保存并应用」，后台会立即切换，无需重启。
5. 勾选「定时时段外继续显示默认游戏」时，没有命中定时计划的时段会显示默认游戏；
   取消勾选时，这些时段会清除「正在玩」状态。

时间使用当前 Windows 服务器的本机时间，包含开始那一分钟、不含结束时间。
计划立即写入同目录的 `game_schedule.json`，并立即发送刷新请求，后台 Worker 不需要重启。
「总览」页会显示当前游戏来自「默认游戏」还是「定时计划」。

游戏状态修改不提供 KOOK 指令入口；KOOK 管理员菜单、`状态` 卡片里都不会出现
游戏控制或定时计划，避免其他用户看到/使用。

## 点歌说明与限制

- QQ 音乐和网易云使用公开网页 API，不是官方授权 SDK；接口可能限流或变更。
- 未登录时，QQ 音乐部分歌曲返回 104003（需要会员），网易云部分歌曲返回无版权。
  机器人会自动尝试下一首同名候选或另一音源；也可以用 `搜歌` 换版本。
- 扫码登录：点歌页「音乐账号」里有「QQ音乐扫码登录」「网易云扫码登录」。
  点击后自动打开 Edge 官方登录页；在浏览器点击登录并用手机 App 扫码，成功后程序
  读取浏览器 Cookie，保存到 `.env`（`KOOK_MUSIC_QQ_COOKIE` /
  `KOOK_MUSIC_QQ_UIN` / `KOOK_MUSIC_NETEASE_COOKIE`），并自动重启机器人。
  Cookie 不会显示在界面中；浏览器会关闭。
- 机器人同一时间只能在一个语音频道播放；换频道前先 `停止`。
- 语音频道里还有其他人时，机器人永远不会自动退出；只有频道里只剩机器人自己时，
  才按 `KOOK_MUSIC_IDLE_LEAVE`（默认 360 秒）退出，与是否正在播放无关。
- 默认循环模式为单曲循环；可在 KOOK 发 `循环` 切换，发送 `菜单` 会显示当前循环模式。
- 单曲循环每轮都会重新获取播放地址；解码器异常退出时会自动换新地址重试一次，
  避免长时间循环后 QQ/网易云播放链接过期。
- 点歌依赖 `ffmpeg.exe`，请保持它与 `KookBot.exe` 同目录。
- 仅供个人/小圈子自用；音乐版权归各平台/权利人，使用公开接口时请遵守平台条款。

## 连接模式（WebSocket / Webhook）

默认使用 WebSocket 长连接，不需要公网端口。设置页新增「连接」页：

- Bot Token 已从「系统」页移到「连接」页；WebSocket 区域只显示 Token，
  Webhook 区域显示 Token 和全部回调设置。
- **WebSocket（直连，默认）**：和以前一样，适合没有公网入口的电脑/服务器。
- **Webhook（公网回调）**：程序在本地监听 HTTP，由 KOOK 主动推送事件。
  需要：
  1. KOOK 开发者后台 → 机器人 → 设置 → 机器人，连接模式选择 **WebHook**，
     填写公网回调地址，例如
     `http://103.151.172.70:5000/khl-wh?compress=0`；
  2. 把后台的 **Verify Token** 填入「连接」页；如果后台启用了消息加密，
     再填 **Encrypt Key**；
  3. 公网能访问本机的 Webhook 端口（云防火墙/安全组 + Windows 防火墙放行，
     或使用 HTTPS 反向代理/内网穿透）；
  4. 保存并应用，机器人重启后在后台点一次「重试」完成 Challenge 验证。

注意：

- WebSocket 和 WebHook 只能二选一，后台模式和 exe 里的模式必须一致；
- 程序本地监听 `0.0.0.0:5000/khl-wh`，不负责公网 HTTPS 证书；如果公网入口是
  HTTPS，请在前端做反向代理到本机 HTTP；
- 回调地址末尾必须带 `?compress=0`（程序按未压缩方式接收）；
- 不要把 Verify Token、Encrypt Key 或 `.env` 发给别人。

对应 `.env` 配置：

```ini
KOOK_CONNECTION_MODE=websocket
KOOK_WEBHOOK_VERIFY_TOKEN=
KOOK_WEBHOOK_ENCRYPT_KEY=
KOOK_WEBHOOK_PORT=5000
KOOK_WEBHOOK_ROUTE=/khl-wh
KOOK_WEBHOOK_PUBLIC_URL=http://103.151.172.70:5000/khl-wh
```

## 配置

复制 `.env.example` 为 `.env` 后修改。完整注释见 `.env.example`，常用项：

```dotenv
KOOK_BOT_TOKEN=机器人 Token
KOOK_GAME_NAME=七日世界
KOOK_GAME_ID=1748969
KOOK_ACTIVITY_ENABLED=true
KOOK_ACTIVITY_INTERVAL=600
KOOK_MUSIC_ENABLED=true
KOOK_MUSIC_SOURCE=all
KOOK_MUSIC_LOOP_MODE=one
KOOK_MUSIC_VOLUME=60
KOOK_MUSIC_IDLE_LEAVE=360
KOOK_MENU_TITLE=KookBot
KOOK_AUTO_ACCEPT_FRIENDS=false
KOOK_FRIEND_WELCOME_MESSAGE=
KOOK_ADMIN_IDS=
GUI_START_MINIMIZED=true
GUI_CLOSE_TO_TRAY=true
```

每日定时游戏计划保存在同目录的 `game_schedule.json`，由设置页「游戏」页维护；
不需要手动编辑。`KOOK_GAME_ID` / `KOOK_GAME_NAME` 是定时外使用的默认游戏。

## 源码运行

Windows 源码调试（本目录已建好 `.venv`）：

```powershell
.\.venv\Scripts\python.exe main.py
```

`main.py` 默认启动设置界面；后台 Worker 由界面拉起：

```powershell
.\.venv\Scripts\python.exe main.py --worker
```

其他命令行工具：

```powershell
.\.venv\Scripts\python.exe main.py --check
.\.venv\Scripts\python.exe main.py --find-game
.\.venv\Scripts\python.exe main.py --find-game --create
```

Linux / Docker 不启动 GUI，直接运行 Worker：

```bash
python main.py --worker
```

仓库也提供 `deploy/install.sh`（Ubuntu/Debian systemd）和 Dockerfile / Compose，
都是按 `--worker` 方式运行的。

## 从源码构建 Windows exe

```powershell
.\.venv\Scripts\python.exe -m pip install pyinstaller
.\.venv\Scripts\python.exe -m PyInstaller `
  --noconfirm --clean --onefile --windowed --name KookBot `
  --icon assets\kook.ico `
  --add-data "assets\kook.ico;assets" `
  --collect-all pystray --collect-all PIL `
  --collect-submodules khl --collect-submodules apscheduler `
  --collect-data tzdata --collect-all Cryptodome `
  main.py
```

构建后把 `assets\bin\ffmpeg.exe` 复制为 `dist\KookBot-Windows\ffmpeg.exe`，
并放入 `.env` 和说明文件（exe 不内置 Token）。使用 `--windowed` 后无控制台窗口；Worker 日志在
`logs\kook-game.log`。

> 本仓库不提交 `assets/bin/ffmpeg.exe`（体积约 105 MB）。从源码构建时请先把
> FFmpeg essentials build 的 `ffmpeg.exe` 放到 `assets/bin/ffmpeg.exe`，或设置
> `KOOK_MUSIC_FFMPEG` / 系统 PATH；发布包中已附带该文件。

## 文件结构

```text
main.py                入口：GUI / Worker / 命令行
gui.py                 中文设置页 + 系统托盘
worker.py              后台 Worker、命令路由、状态文件
worker_supervisor.py   GUI 对 Worker 的启动、守护、重启
bot_features.py        KOOK 指令和按钮菜单
cards.py               KOOK 卡片消息
game_schedule.py       游戏搜索结果的每日定时与时间段判断
music_api.py           QQ 音乐 / 网易云搜索与取流
music_manager.py       点歌队列、FFmpeg Opus/RTP 推流
kook_rest.py           官方 REST API 封装
app_config.py          路径 / .env / 状态文件
app_logging.py         日志设置
win_utils.py           单实例互斥、托盘事件、注册表自启
assets/kook.ico        应用图标
assets/bin/ffmpeg.exe  点歌推流用 FFmpeg
deploy/                systemd / Linux 安装
tests/                 单元测试
```

## 常见问题

- **界面启动后没看到窗口**：第一次会显示；之后按「启动时自动最小化」隐藏到托盘。
  双击 `KookBot.exe` 或点击托盘图标可重新打开。
- **点歌没声音**：确认机器人已加入语音频道且有权限；确认 `ffmpeg.exe` 与 exe 同目录；
  查看 `logs\kook-game.log` 中的 ffmpeg/voice 日志。
- **QQ 音乐提示需要会员**：未登录的公开接口限制；换免费版本，或在点歌页扫码登录 QQ 音乐。
- **机器人不在线**：看设置页的状态和日志；`Token` 是否被重置、机器人是否还在服务器。
- **搜索游戏提示无法显示**：说明官方游戏列表里没有匹配项，换一个游戏名；搜索只查询
  列表，不会自动创建自定义游戏。
- **定时不切换**：确认「游戏」页开启了「启用游戏状态」、计划勾选了「启用」，
  并且 Windows 时间是正确时区；看日志里的「来源=定时计划」是否出现。
- **Windows SmartScreen 拦截**：exe 无代码签名，点「更多信息 → 仍要运行」。
- **CPU/内存偏高**：正在播放时 FFmpeg 解码/编码会占用一定 CPU；停止点歌后释放。

## 官方接口与第三方

- [游戏状态接口](https://developer.kookapp.cn/doc/http/game)
- [语音接口](https://developer.kookapp.cn/doc/http/voice)
- [接口规范](https://developer.kookapp.cn/doc/reference)
- [WebSocket](https://developer.kookapp.cn/doc/websocket)
- [khl.py](https://github.com/TWT233/khl.py)
- 点歌使用 QQ 音乐、网易云的公开网页接口；FFmpeg 为 GPLv3 构建，
  详见发布包内的 `THIRD_PARTY_NOTICES.txt` 与 `LICENSE-FFMPEG-GPLv3.txt`。

## 安全

- `KookBot.exe` 不内置 Token；Token 保存在同目录 `.env`。不要把 `.env` 或整个
  已配置文件夹外传，也不要上传公开仓库。
- 不要把 Token 贴到公开聊天；若怀疑泄露，到开发者后台重置 Token。
- 管理指令仅服务器主和 `KOOK_ADMIN_IDS` 可用。
