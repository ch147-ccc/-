# 抖音自动续火花 · Windows 桌面版

> 扫码一次，之后每天自动给选定的好友发一个「续火花」表情，把聊天火花续上。
> 带图形界面：一眼看清今天谁续了、谁没续，一键补发。

![platform](https://img.shields.io/badge/platform-Windows%2010%2F11-0078D4)
![python](https://img.shields.io/badge/python-3.10%2B-3776AB)
![playwright](https://img.shields.io/badge/playwright-Edge-2EAD33)
![license](https://img.shields.io/badge/license-MIT-green)

---

## 这是什么

抖音的聊天火花（连续互聊天数）三天不聊就会熄灭，很多人每天靠互发一个表情维持。
这件事本身无聊但必须每天做，人一多就变成负担。

这个工具把它变成两步：

1. **第一次**：扫码登录 → 自动扫描你的会话列表 → 勾选要续火花的人 → 保存；
2. **之后**：每天 00:10 和 09:30 自动给这些人各发一个「续火花」表情；当天已经发过就直接退出，不重复打扰。

不需要填账号密码，全程走你自己的浏览器会话；随时关掉、随时改名单。

> 📖 **第一次用**：直接看 **[零基础使用说明](docs/使用说明.md)** —— 从装 Python 到发出第一个表情，7 步，每步都写了「怎么确认成功」。
> 🔧 **想改代码**：看 **[技术细节与维护笔记](docs/技术细节.md)** —— 选择器清单、6 个踩过的坑、判重与日志格式。

---

## 功能一览

| 功能 | 说明 |
| --- | --- |
| 📊 今日状态面板 | 每个对象一行：绿色 ✔ 显示今天几点发的，红色 ✖ 表示今天还没续 |
| ⚡ 一键续火花 | 只补发今天还没发的对象，发过的自动跳过 |
| 🔁 全部重发 | 无视判重，对所有对象再发一次 |
| 🔍 扫描好友并勾选 | 自动读取会话列表，列出所有好友供勾选，**群聊自动过滤** |
| 🔑 扫码登录 | 弹出 Edge 扫码，登录成功后自动开始扫描好友 |
| ⏰ 每日定时 | 一条 `schtasks` 计划任务，每天 00:10 / 09:30 各跑一次 |
| 🧾 留痕可查 | 每次发送记日志、留截图，失败也能看到当时页面长什么样 |
| 🧹 自动清缓存 | 每轮结束清理 Edge 缓存，避免 profile 越滚越大 |

---

## 快速开始

### 前提

- Windows 10 / 11
- Microsoft Edge（系统自带，无需额外安装浏览器）
- Python 3.10+（3.12 测试通过）
- 能正常访问 `www.douyin.com`

### 方式一：下载 exe（适合不想碰命令行的人）

1. 安装 Python 3.12：<https://www.python.org/downloads/>，安装时勾选 **Add python.exe to PATH**。
2. 打开 PowerShell（Win 键 → 输入 `powershell`），执行：

   ```powershell
   pip install playwright
   ```

3. 到本仓库 **[Releases](../../releases/latest)** 下载 `spark-assistant-v1.0.0.zip`，解压到任意目录（解压后 `续火花助手.exe` 与 `spark_auto.py` 已经在**同一个文件夹**里，别拆开）。
4. 双击 `续火花助手.exe` → 点「扫码登录（登录后自动扫描）」→ 手机抖音扫码 → 勾选好友 → 保存 → 点「一键续火花」。

> exe 只是界面外壳，真正的操作由 `spark_auto.py` + 本机 Python 完成，所以两者必须在一起。

### 方式二：源码运行（适合想看代码 / 想改的人）

```powershell
git clone https://github.com/ch147-ccc/-.git
cd 仓库目录
pip install -r requirements.txt
python spark_gui.py
```

只想用命令行、不要界面也行：

```powershell
python spark_auto.py login        # 扫码登录（会清空旧登录态）
python spark_auto.py status       # 看今天的状态
python spark_auto.py run          # 补发今天还没发的
python spark_auto.py sendall      # 全部重发
python spark_auto.py check        # 只截图不发送，用来验证是否点开了正确会话
python spark_auto.py friendsjson  # 扫描会话列表，输出 JSON
python spark_auto.py daemon       # 等到计划时刻执行一次（计划任务调用的就是它）
```

---

## 界面与按钮

```
┌──────────────────────────────────────────┐
│  今天已续 2/2 ✓                          │  ← 一眼判断今天够不够
│  现在 2026-12-21 09:43  上次执行 09:30   │
│ ┌ 续火花对象 ─────────────────────────┐ │
│ │ ✔  好友A   已发 2026-12-21 09:30:20 │ │
│ │ ✖  好友B   今天未发                │ │
│ └─────────────────────────────────────┘ │
│ [一键续火花] [全部重发] [扫描好友并勾选]  │
│ [扫码登录（登录后自动扫描）]   [打开日志] │
│ ┌ 日志 ───────────────────────────────┐ │
│ └─────────────────────────────────────┘ │
└──────────────────────────────────────────┘
```

| 按钮 | 什么时候点 |
| --- | --- |
| 一键续火花 | 下午发现今天还没续 → 补发；已发过的不会重复发 |
| 全部重发 | 想给自己所有对象都再发一次（不怕重复时用） |
| 扫描好友并勾选 | 加人 / 减人。扫完弹窗勾选，保存即生效 |
| 扫码登录 | 只有 cookie 过期、或要换账号时才点。**它会清空旧登录态，必须重新扫码** |
| 刷新 | 只读状态，不开浏览器 |

---

## 每日自动（计划任务）

在程序目录下执行：

```powershell
powershell -ExecutionPolicy Bypass -File .\install-task.ps1
```

它会创建一个名为 `SparkAutoDaily` 的计划任务：

- 每天 **00:10** 和 **09:30** 各触发一次；
- 当天已经给所有对象发过 → 直接退出，不弹浏览器；
- 只对「还没发的对象」发，不会重复打扰同一个人。

取消自动：

```powershell
schtasks /delete /tn SparkAutoDaily /f
```

> 设计上是**错过不补跑**：只有这两个时间点。电脑关机/休眠错过就跳过当天，避免半夜突然弹窗。

---

## 数据与隐私

| 路径 | 内容 | 要不要外传 |
| --- | --- | --- |
| `state/sparkflow-session.json` | 登录 cookie | ❌ 绝对不要，等于账号密码 |
| `state/edge-profile/` | 浏览器 profile，同样含登录态 | ❌ 不要 |
| `logs/spark.log` | 运行日志（好友名、发送结果） | ⚠️ 含好友昵称，分享前自行删除 |
| `shots/*.png` | 每次发送/检查的截图，含聊天内容 | ⚠️ 同上 |
| `targets.json` | 你的续火花对象名单 | ⚠️ 按需 |

仓库里的 `.gitignore` 已经把这些排除，**请勿手动 `git add -f`** 提交它们。
想分享给别人用，直接给一个干净目录（只有 exe + `spark_auto.py` + 配置），让对方自己扫码即可。

---

## 常见问题

<details>
<summary>点了发送但没反应 / 提示「未打开会话」</summary>

会话列表项绑的是真实鼠标事件，脚本已经改为「按坐标真实点击 + 校验右侧会话标题」。如果仍失败，看 `shots/fail-*.png`：
- 列表里没有这个人 → 先手动给他发条消息，让会话出现在列表顶部；
- 页面停在登录/验证 → 重新扫码登录。
</details>

<details>
<summary>显示「需要重新登录」</summary>

cookie 过期。点「扫码登录（登录后自动扫描）」重新扫码即可。注意此操作会清空旧 profile。
</details>

<details>
<summary>扫描好友只扫到最近聊过的人</summary>

抖音网页版左侧是**会话列表**，不是完整好友列表。很久没聊的人不在里面——先给他发一条消息（哪怕一个表情），再扫描就会出现。
</details>

<details>
<summary>会不会把「群」也当成好友发</summary>

不会。好友项 DOM 带 `.semi-avatar`，群项是 `img.commonConversationIcon`，脚本按结构区分，群聊直接过滤掉，不靠名字里有没有「群」字猜。
</details>

<details>
<summary>杀毒软件报毒 / Windows 提示「已保护你的电脑」</summary>

exe 由 PyInstaller 打包、没有代码签名，容易被误报。点「更多信息 → 仍要运行」，或直接用源码跑 `pythonw spark_gui.py`。
</details>

<details>
<summary>找不到 python / 提示启动失败</summary>

在程序目录新建 `python-path.txt`，第一行写 `python.exe` 的完整路径，例如：

```
C:\Users\你的用户名\AppData\Local\Programs\Python\Python312\python.exe
```
</details>

<details>
<summary>抖音改版了怎么办</summary>

选择器集中在 `spark_auto.py` 顶部和 `send_emoji()` / `_mouse_click_item()` 里，改版后主要维护这几处。用 `python spark_auto.py check` 可以只截图不发送，方便快速定位是哪一步失效。
</details>

---

## 工作原理（给开发者）

- **浏览器**：Playwright 以 `channel="msedge"` + `launch_persistent_context` 启动系统自带 Edge，复用本地 profile，无需下载 Chromium。
- **登录**：扫码后把 `storage_state` 落到 `state/sparkflow-session.json`，之后每次启动先注入 cookies。
- **找人**：会话列表是虚拟列表，脚本按列表项中心坐标真实点击鼠标（`el.click()` 不触发切换），再用右侧会话区顶部标题做**校验**，避免"以为点开了其实是上一个人"。
- **发消息**：点表情入口 → 在面板里找名为「续火花」的表情项 → 点发送按钮。
- **判重**：读 `logs/spark.log` 当天的 `SENT-OK target=<name>` 行，按**对象逐个**判断，新加的人不会被历史记录挡住。
- **可靠退出**：文件锁 `state/*.lock` 防并发，`pythonw` 无窗口运行，执行完自动清理缓存。

目录结构：

```
├─ spark_auto.py       核心：登录 / 找人 / 发消息 / 调度
├─ spark_gui.py        Tkinter 界面（打包成 exe 的就是它）
├─ config.json         计划时刻
├─ targets.json        续火花对象名单
├─ install-task.ps1    创建每日计划任务
├─ docs/
│  ├─ 使用说明.md       给完全不懂命令行的人
│  └─ 技术细节.md       选择器、判重、踩过的坑
├─ state/              登录态与浏览器 profile（.gitignore）
├─ logs/               运行日志（.gitignore）
└─ shots/              过程截图（.gitignore）
```

---

## 已知限制

- 只支持 **Windows**，依赖 Edge 与 Windows 计划任务；
- 只能选**会话列表里出现过**的人；
- 计划任务需要**用户已登录**（`InteractiveToken`），未登录状态下不运行；
- 抖音前端改版可能导致选择器失效，需要更新脚本；
- 不发文字、不群发、不读取他人消息内容，只做「打开会话 → 发一个表情」。

---

## 免责声明

本项目仅供个人学习与自用，用于减少重复的手工操作。
使用自动化脚本操作抖音可能违反平台《用户协议》中的相关条款，可能导致功能受限或账号风险，**请自行评估并承担后果**。
请勿用于营销、骚扰、批量群发等用途；请勿将你的登录态（`state/` 目录）分享给任何人。

---

## License

[MIT](LICENSE) © 2026 ch147-ccc
