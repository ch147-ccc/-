# -*- coding: utf-8 -*-
"""抖音自动续火花脚本

每天在设定时刻，用 Edge 打开抖音聊天，找到指定好友，发一个「续火花」互动表情。
纯本地 Playwright 操作 DOM，不调用任何 AI / 云端接口，零 token 消耗。

命令：
    python spark_auto.py run       检查并发送（无头，适合手动跑）
    python spark_auto.py daemon    等待到计划时刻 → 发一次 → 退出（给自启用）
    python spark_auto.py check     只检查不发送，出截图给你看
    python spark_auto.py login     重新扫码登录（弹 Edge 窗口）
    python spark_auto.py status    看计划时刻、登录态、今日发送记录
    python spark_auto.py install   检查自启项是否就位
    python spark_auto.py uninstall 移除自启项
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

# 允许外部（例如打包后的 GUI）用 SPARK_ROOT 指定配置/登录态所在目录
ROOT = Path(os.environ.get("SPARK_ROOT") or Path(__file__).resolve().parent)
STATE = ROOT / "state"
SHOTS = ROOT / "shots"
LOGS = ROOT / "logs"
SESSION = STATE / "sparkflow-session.json"
TARGETS_FILE = ROOT / "targets.json"
CONFIG_FILE = ROOT / "config.json"
LOG_FILE = LOGS / "spark.log"
LOCK_FILE = STATE / "spark.lock"
PID_FILE = STATE / "daemon.pid"
PROFILE_DIR = STATE / "edge-profile"

CHAT_URL = "https://www.douyin.com/chat"
EMOJI_NAME = "续火花"
EDGE_CHANNEL = "msedge"
SESSION_COOKIES = {"sessionid", "sessionid_ss", "sid_tt"}

# ============ 关键：必须在 import playwright 之前把临时目录钉死 ============
# 系统 %TEMP% 在某些环境下不可写，Playwright 会报
#   EPERM: operation not permitted, mkdtemp '...\Temp\playwright-artifacts-XXXXXX'
# 由 VBS / 计划任务拉起的进程不继承父 shell 的环境变量，所以这里硬编码。
_TMP_DIR = ROOT / ".tmp"
try:
    _TMP_DIR.mkdir(parents=True, exist_ok=True)
    _probe = _TMP_DIR / f".probe-{os.getpid()}"
    _probe.mkdir(exist_ok=True)
    _probe.rmdir()
except Exception:
    import tempfile
    _TMP_DIR = Path(tempfile.gettempdir())
os.environ["TMP"] = str(_TMP_DIR)
os.environ["TEMP"] = str(_TMP_DIR)
os.environ["TMPDIR"] = str(_TMP_DIR)

for _d in (STATE, SHOTS, LOGS):
    _d.mkdir(parents=True, exist_ok=True)


def log(msg: str) -> None:
    line = f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {msg}"
    print(line, flush=True)
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


# ============ 配置 ============

DEFAULT_CONFIG = {
    # 每天要执行发送的目标时刻；取「今天还没过的那一个」
    "schedule": ["00:10", "09:30"],
    "cross_midnight": True,
}


def load_config() -> dict:
    cfg = dict(DEFAULT_CONFIG)
    if CONFIG_FILE.exists():
        try:
            # utf-8-sig：兼容记事本/PowerShell 写出的 BOM
            data = json.loads(CONFIG_FILE.read_text(encoding="utf-8-sig"))
            if isinstance(data, dict):
                cfg.update({k: v for k, v in data.items() if k in DEFAULT_CONFIG})
        except Exception as e:
            log(f"config.json 解析失败，用默认值：{e}")
    else:
        CONFIG_FILE.write_text(
            json.dumps(DEFAULT_CONFIG, ensure_ascii=False, indent=2), encoding="utf-8")
    return cfg


def parse_hhmm(s: str) -> tuple[int, int]:
    h, m = str(s).strip().split(":")
    return int(h), int(m)


def today_target() -> datetime:
    """今天还没过的第一个计划时刻；都过了就返回最早的（表示立刻执行）。"""
    cfg = load_config()
    slots = sorted(cfg.get("schedule") or DEFAULT_CONFIG["schedule"], key=parse_hhmm)
    now = datetime.now()
    for s in slots:
        h, m = parse_hhmm(s)
        t = now.replace(hour=h, minute=m, second=0, microsecond=0)
        if t > now:
            return t
    h, m = parse_hhmm(slots[0])
    return now.replace(hour=h, minute=m, second=0, microsecond=0)


def load_targets() -> list[str]:
    if TARGETS_FILE.exists():
        try:
            data = json.loads(TARGETS_FILE.read_text(encoding="utf-8-sig"))
            if isinstance(data, list):
                return [str(x).strip() for x in data if str(x).strip()]
        except Exception:
            return []
        return []
    defaults: list[str] = []
    TARGETS_FILE.write_text(
        json.dumps(defaults, ensure_ascii=False, indent=2), encoding="utf-8")
    return defaults


def done_today() -> set[str]:
    """今天已经成功发过的好友（扫日志里的 SENT-OK）。"""
    if not LOG_FILE.exists():
        return set()
    today = datetime.now().strftime("%Y-%m-%d")
    names = load_targets()
    done: set[str] = set()
    try:
        with open(LOG_FILE, encoding="utf-8", errors="ignore") as f:
            for line in f:
                if not line.startswith(f"[{today}"):
                    continue
                if "SENT-OK" not in line:
                    continue
                for n in names:
                    if f"target={n}" in line:
                        done.add(n)
    except Exception:
        pass
    return done


def _pending_targets() -> list[str]:
    """今天还没续成功的对象（按名字判重）。"""
    done = done_today()
    return [t for t in load_targets() if t not in done]


# ============ 进程锁 ============
def acquire_lock() -> bool:
    if LOCK_FILE.exists():
        try:
            age = datetime.now().timestamp() - LOCK_FILE.stat().st_mtime
            if age < 1200 and LOCK_FILE.read_text(encoding="utf-8").strip().isdigit():
                return False
        except Exception:
            pass
    LOCK_FILE.write_text(str(os.getpid()), encoding="utf-8")
    return True


def release_lock() -> None:
    try:
        LOCK_FILE.unlink()
    except FileNotFoundError:
        pass


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        try:
            out = subprocess.run(
                ["tasklist", "/FI", f"PID eq {pid}", "/NH"],
                capture_output=True, text=True, encoding="mbcs", errors="replace",
            ).stdout or ""
            return str(pid) in out
        except Exception:
            return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


# ============ 网络 ============

async def wait_network(timeout: int = 90) -> bool:
    """不依赖第三方库：直接用标准库 urllib 探一下是否通网。"""
    import urllib.request

    def probe() -> int:
        req = urllib.request.Request(
            "https://www.douyin.com",
            headers={"User-Agent": "Mozilla/5.0"},
        )
        with urllib.request.urlopen(req, timeout=8) as r:
            return r.status

    for _ in range(max(1, timeout // 3)):
        try:
            code = await asyncio.to_thread(probe)
            if code < 500:
                log(f"网络就绪 (HTTP {code})")
                return True
        except Exception:
            pass
        await asyncio.sleep(3)
    return False


# ============ 浏览器 ============

async def open_chat(pw, headless: bool):
    PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    ctx = await pw.chromium.launch_persistent_context(
        str(PROFILE_DIR),
        channel=EDGE_CHANNEL,
        headless=headless,
        viewport={"width": 1400, "height": 950},
        locale="zh-CN",
        args=["--disable-blink-features=AutomationControlled"],
    )
    if SESSION.exists():
        try:
            data = json.loads(SESSION.read_text(encoding="utf-8-sig"))
            cookies = data.get("cookies") or []
            if cookies:
                await ctx.add_cookies(cookies)
        except Exception as e:
            log(f"注入 storage_state 失败：{e}")

    page = ctx.pages[0] if ctx.pages else await ctx.new_page()
    await page.goto(CHAT_URL, wait_until="domcontentloaded", timeout=60000)
    # 新 profile 首次注入 cookie 时，抖音会弹「是否保存登录信息？」
    # 不点掉它，页面一直卡在遮罩上，会话列表永远不渲染。
    await dismiss_save_prompt(page)
    return ctx, ctx, page


async def dismiss_save_prompt(page, rounds: int = 3) -> bool:
    clicked = False
    for _ in range(rounds):
        try:
            btn = page.locator('button:has-text("保存"), div[role="button"]:has-text("保存")').first
            if await btn.count() and await btn.is_visible():
                await btn.click()
                clicked = True
                log("已点「保存登录信息」")
                await page.wait_for_timeout(2500)
                continue
        except Exception:
            pass
        try:
            x = page.locator('[class*="close"], [aria-label*="关闭"]').first
            if await x.count() and await x.is_visible():
                await x.click()
                await page.wait_for_timeout(1200)
        except Exception:
            pass
        break
    return clicked


async def close_browser(ctx) -> None:
    try:
        await ctx.close()
    except Exception:
        pass


# 可安全删除的 Edge 缓存目录（相对 edge-profile）。登录态不在这些目录里。
CACHE_DIRS = [
    r"Default\Cache",
    r"Default\Code Cache",
    r"Default\GPUCache",
    r"Default\DawnGraphiteCache",
    r"Default\DawnWebGPUCache",
    r"Default\Service Worker\CacheStorage",
    r"Default\Service Worker\ScriptCache",
    r"GrShaderCache",
    r"ShaderCache",
    r"GraphiteDawnCache",
    r"BrowserMetrics",
    r"Default\EdgeCoupon",
]


def prune_cache() -> tuple[int, int]:
    """删掉 Edge 缓存，返回 (删了多少字节, 删了多少文件)。

    必须在浏览器完全关闭之后调用，否则文件被占用删不掉。
    load_statistics.db-wal 在进程退出后通常会被 Edge 自己合并掉；
    如果还剩着就说明是异常残留，一并清掉。
    """
    import shutil

    if not PROFILE_DIR.exists():
        return 0, 0

    freed = 0
    files = 0
    for rel in CACHE_DIRS:
        target = PROFILE_DIR / rel
        if not target.exists():
            continue
        try:
            for p in target.rglob("*"):
                if p.is_file():
                    try:
                        freed += p.stat().st_size
                        files += 1
                    except OSError:
                        pass
        except OSError:
            pass
        try:
            shutil.rmtree(target, ignore_errors=True)
        except Exception:
            pass

    # 异常残留的预写日志
    for name in ("load_statistics.db-wal", "load_statistics.db-shm"):
        p = PROFILE_DIR / "Default" / name
        if p.exists():
            try:
                freed += p.stat().st_size
                p.unlink()
                files += 1
            except OSError:
                pass

    return freed, files


def log_cache_cleanup() -> None:
    """静默清理，只在有释放时记一行日志。"""
    try:
        freed, files = prune_cache()
    except Exception as e:
        log(f"缓存清理跳过：{e}")
        return
    if files:
        log(f"已清理缓存 {files} 个文件，释放 {freed / 1048576:.1f} MB")


async def has_session(ctx) -> bool:
    for dom in ("https://www.douyin.com", "https://creator.douyin.com"):
        try:
            names = {c["name"] for c in await ctx.cookies(dom)}
            if names & SESSION_COOKIES:
                return True
        except Exception:
            continue
    return False


async def grab(page, name: str) -> str:
    p = SHOTS / f"{name}-{datetime.now():%m%d-%H%M%S}.png"
    try:
        await page.screenshot(path=str(p), full_page=False)
        return p.name
    except Exception:
        return ""


# ============ 页面操作 ============

WAIT_JS = """
() => {
    const convs = [...document.querySelectorAll('[class*="conversation"], [class*="sessionItem"]')];
    const texts = convs.map(e => (e.innerText||'').trim()).filter(t => t.length > 0);
    return {
        convCount: convs.length,
        textCount: texts.length,
        sample: texts.slice(0, 2),
        hasLogin: !!document.querySelector('[class*="login"]'),
    };
}
"""


async def wait_chat_ready(page, timeout: int = 45) -> bool:
    for _ in range(timeout):
        try:
            st = await page.evaluate(WAIT_JS)
        except Exception:
            await asyncio.sleep(1)
            continue
        if st["textCount"] >= 1:
            log(f"会话列表已渲染：{st['textCount']} 条可见，样本 {st['sample'][:1]}")
            return True
        if st["hasLogin"] and st["convCount"] == 0:
            log("页面仍是登录态缺失（登录框存在），需要重新 login")
            return False
        await asyncio.sleep(1)
    return False


async def _conversation_open(page, friend: str) -> bool:
    try:
        return await page.evaluate(
            """(name) => {
                const ed = document.querySelector('div[contenteditable="true"]');
                if (!ed) return false;
                const txt = document.body.innerText || '';
                return txt.indexOf(name) >= 0;
            }""", friend)
    except Exception:
        return False


async def _header_matches(page, friend: str) -> bool:
    """会话区顶部标题是不是这个好友（比「页面任意位置出现名字」可靠）。"""
    try:
        return await page.evaluate(
            """(name) => {
                for (const e of document.querySelectorAll('div,span')) {
                    const r = e.getBoundingClientRect();
                    if (r.x < 300 || r.y > 70 || r.width <= 0 || r.height <= 0) continue;
                    const t = (e.innerText || '').trim();
                    if (t.startsWith(name) && t.length < 40) return true;
                }
                return false;
            }""", friend)
    except Exception:
        return False


async def _mouse_click_item(page, friend: str) -> bool:
    """在会话列表里用真实鼠标点该好友的列表项。

    抖音列表项绑的是鼠标事件，对元素直接 el.click() 不会切换会话
    （首条会话因为默认选中，会让人误以为点成功了）。
    """
    try:
        pt = await page.evaluate(
            """(name) => {
                const items = [...document.querySelectorAll('div,li')].filter(e => {
                    const t = (e.innerText || '').trim();
                    if (!t.startsWith(name)) return false;
                    if (t.length < name.length + 4) return false;
                    if (t.length > name.length + 400) return false;
                    const r = e.getBoundingClientRect();
                    return r.width > 100 && r.height >= 40 && r.height <= 110 && r.x < 360;
                });
                if (!items.length) return null;
                items.sort((a, b) => {
                    const ra = a.getBoundingClientRect(), rb = b.getBoundingClientRect();
                    return ra.width * ra.height - rb.width * rb.height;
                });
                const r = items[0].getBoundingClientRect();
                return {x: r.x + r.width / 2, y: r.y + r.height / 2};
            }""", friend)
    except Exception:
        return False
    if not pt:
        return False
    try:
        await page.mouse.move(pt["x"], pt["y"])
        await page.wait_for_timeout(180)
        await page.mouse.click(pt["x"], pt["y"])
        await page.wait_for_timeout(2600)
        return True
    except Exception:
        return False


async def open_friend(page, friend: str) -> bool:
    """点开好友会话。优先点会话列表项，不优先搜索（搜索结果里点联系人不进会话）。"""
    # 1) 会话列表里找该好友的列表项，用真实鼠标点
    if await _mouse_click_item(page, friend) and await _header_matches(page, friend):
        return True

    # 2) 精确文本退路
    for sel in (f'text="{friend}"', friend):
        try:
            loc = page.locator(sel).first
            if await loc.count() and await loc.is_visible():
                await loc.click()
                await page.wait_for_timeout(2800)
                if await _header_matches(page, friend):
                    return True
        except Exception:
            continue

    # 3) 最后才搜索：点「发消息」按钮，不点联系人名字
    try:
        box = page.locator("input[placeholder*='搜索']").first
        if await box.count():
            await box.click()
            await box.fill(friend)
            await page.wait_for_timeout(2500)
            sent = False
            for sel in ('text=发消息', 'button:has-text("发消息")',
                        'div[role="button"]:has-text("发消息")'):
                try:
                    btn = page.locator(sel).first
                    if await btn.count() and await btn.is_visible():
                        await btn.click()
                        await page.wait_for_timeout(3000)
                        sent = True
                        break
                except Exception:
                    continue
            if sent and await _header_matches(page, friend):
                return True
            try:
                cancel = page.locator('text=取消').first
                if await cancel.count() and await cancel.is_visible():
                    await cancel.click()
                    await page.wait_for_timeout(1500)
            except Exception:
                pass
    except Exception:
        pass
    return False


async def send_emoji(page) -> bool:
    """打开表情面板 → 点「续火花」→ 点发送。"""
    # 开面板
    opened = False
    for sel in ('svg.messageMsgInputiconAction', '[class*="iconAction"]'):
        try:
            btn = page.locator(sel).last
            if await btn.count() and await btn.is_visible():
                await btn.click()
                await page.wait_for_timeout(1800)
                opened = True
                break
        except Exception:
            continue
    if not opened:
        log("  未找到表情按钮")
        return False

    # 找「续火花」
    hit = False
    for sel in ('[class*="emojiItemDesc"]', '[class*="emojiItem"]'):
        try:
            items = page.locator(sel)
            n = await items.count()
            for i in range(n):
                it = items.nth(i)
                try:
                    name = (await it.inner_text()).strip()
                except Exception:
                    continue
                if name != EMOJI_NAME:
                    continue
                box = await it.bounding_box()
                if not box or box["width"] <= 0:
                    continue
                # 点父元素才生效
                await it.locator("xpath=..").click()
                hit = True
                break
        except Exception:
            continue
        if hit:
            break
    if not hit:
        log(f"  表情面板里没找到「{EMOJI_NAME}」")
        return False

    await page.wait_for_timeout(1200)

    # 发送
    for sel in ('svg.messageMsgInputpublishBtn', '[class*="publishBtn"]',
                'button:has-text("发送")'):
        try:
            btn = page.locator(sel).last
            if await btn.count() and await btn.is_visible():
                await btn.click()
                await page.wait_for_timeout(2500)
                return True
        except Exception:
            continue
    try:
        await page.keyboard.press("Enter")
        await page.wait_for_timeout(2000)
        return True
    except Exception:
        return False


# ============ 主流程 ============

SCAN_JS = r"""() => {
    const out = [];
    for (const e of document.querySelectorAll('[data-e2e="conversation-item"]')) {
        const r = e.getBoundingClientRect();
        if (r.width < 120 || r.width > 420) continue;
        const isGroup = !!(e.querySelector('img.commonConversationIcon') || !e.querySelector('.semi-avatar'));
        const lines = (e.innerText || '').split('\n').map(s => s.trim()).filter(Boolean);
        if (!lines.length) continue;
        out.push({
            name: lines[0].replace(/\u00a0/g, ' ').trim(),
            kind: isGroup ? 'group' : 'friend',
            sub: lines.slice(1, 3).join(' · ').replace(/\u00a0/g, ' ')
        });
    }
    return out;
}"""


async def scan_conversations(page, max_scrolls: int = 14) -> list[dict]:
    """扫描左侧会话列表（虚拟列表，需要滚动累积）。返回去重后的条目。"""
    found: dict[str, dict] = {}
    stall = 0
    for i in range(max_scrolls):
        try:
            batch = await page.evaluate(SCAN_JS)
        except Exception:
            break
        added = 0
        for it in batch:
            name = (it.get("name") or "").strip()
            if name and name not in found:
                found[name] = {"name": name, "kind": it.get("kind", "friend"),
                               "sub": it.get("sub", "")}
                added += 1
        log(f"  扫描第 {i + 1} 屏：新增 {added} 个，累计 {len(found)} 个")
        if added == 0:
            stall += 1
            if stall >= 3:
                break
        else:
            stall = 0
        try:
            await page.mouse.move(200, 460)
            await page.mouse.wheel(0, 780)
        except Exception:
            break
        await page.wait_for_timeout(850)
    return list(found.values())


async def scan_friends(headless: bool = True) -> dict:
    from playwright.async_api import async_playwright

    async with async_playwright() as pw:
        ctx, _browser, page = await open_chat(pw, headless=headless)
        try:
            if not await has_session(ctx):
                return {"error": "登录态失效，请先点「重新登录」扫码"}
            if not await wait_chat_ready(page):
                return {"error": "会话列表未就绪"}
            await page.wait_for_timeout(1800)
            items = await scan_conversations(page)
            friends = [i for i in items if i["kind"] == "friend"]
            groups = [i for i in items if i["kind"] != "friend"]
            log(f"扫描完成：好友 {len(friends)} 个，群聊 {len(groups)} 个（群已忽略）")
            return {"friends": friends, "groups": [g["name"] for g in groups],
                    "total": len(items)}
        finally:
            await close_browser(ctx)


def cmd_friends_json() -> int:
    data = asyncio.run(scan_friends(headless=True))
    log_cache_cleanup()
    print(json.dumps(data, ensure_ascii=False))
    return 0 if "error" not in data else 6


async def run(mode: str = "run", headless: bool = True) -> int:
    if not SESSION.exists():
        log(f"缺少登录态 {SESSION.name}，先执行：python spark_auto.py login")
        return 2

    targets = load_targets()
    if not targets:
        log("targets.json 里没有对象，先扫码登录后扫描好友并勾选")
        return 2
    if not await wait_network():
        log("网络不可用，放弃本次")
        return 3

    done = done_today()
    pending = [t for t in targets if t not in done]
    if mode == "run" and not pending:
        log(f"今日已全部续过：{sorted(done)}")
        return 0
    log(f"目标 {targets}，今日已发 {sorted(done) or '无'}，待处理 {pending or targets}")

    from playwright.async_api import async_playwright

    async with async_playwright() as pw:
        ctx, _browser, page = await open_chat(pw, headless=headless)
        try:
            if not await has_session(ctx):
                log("登录态失效（cookie 里没有 sessionid）")
                await grab(page, "fail-session")
                return 4

            if not await wait_chat_ready(page):
                log("会话列表未就绪")
                await grab(page, "fail-render")
                return 5

            for friend in (pending if mode == "run" else targets):
                log(f"→ target={friend}")
                if not await open_friend(page, friend):
                    log(f"  未打开会话：{friend}")
                    await grab(page, f"fail-{friend}")
                    continue
                log("  会话已打开")

                if mode == "check":
                    name = await grab(page, f"check-{friend}")
                    log(f"  check 模式不发送，截图 {name}")
                    continue


                if await send_emoji(page):
                    name = await grab(page, f"sent-{friend}")
                    log(f"SENT-OK target={friend} emoji={EMOJI_NAME} shot={name}")
                    try:
                        await ctx.storage_state(path=str(SESSION))
                    except Exception:
                        pass
                else:
                    name = await grab(page, f"fail-{friend}")
                    log(f"SENT-FAIL target={friend} shot={name}")
                await page.wait_for_timeout(2500)
        finally:
            await close_browser(ctx)
        # 浏览器已退出，缓存可以安全删除
        log_cache_cleanup()
    return 0


# ============ 登录 ============

LOGIN_JS = r"""
import asyncio, sys
from pathlib import Path
from playwright.async_api import async_playwright

ROOT = Path(r"{root}")
SESSION = ROOT / "state" / "sparkflow-session.json"
PROFILE = ROOT / "state" / "edge-profile"
SESSION_COOKIES = {{"sessionid", "sessionid_ss", "sid_tt"}}

async def main():
    # 重新登录 = 全新账号：清掉旧 profile 与旧登录态，避免旧账号 cookie 残留
    import shutil
    shutil.rmtree(PROFILE, ignore_errors=True)
    if SESSION.exists():
        SESSION.unlink()
    PROFILE.mkdir(parents=True, exist_ok=True)
    async with async_playwright() as p:
        ctx = await p.chromium.launch_persistent_context(
            str(PROFILE), channel="msedge", headless=False,
            viewport={{"width": 1280, "height": 850}}, locale="zh-CN",
            args=["--disable-blink-features=AutomationControlled"])
        pg = ctx.pages[0] if ctx.pages else await ctx.new_page()
        await pg.goto("https://www.douyin.com/chat", wait_until="domcontentloaded", timeout=60000)
        await pg.wait_for_timeout(4000)
        print("请在弹出的 Edge 窗口里扫码登录（180 秒）", flush=True)
        ok = False
        for i in range(180):
            await asyncio.sleep(1)
            names = {{c["name"] for c in await ctx.cookies("https://www.douyin.com")}}
            if names & SESSION_COOKIES:
                ok = True
                break
        if ok:
            await pg.wait_for_timeout(3000)
            for sel in ['button:has-text("保存")', 'text=保存']:
                try:
                    bt = pg.locator(sel).first
                    if await bt.count() and await bt.is_visible():
                        await bt.click(); print("已点保存", flush=True); break
                except Exception:
                    pass
            await pg.reload(wait_until="domcontentloaded")
            await pg.wait_for_timeout(9000)
            info = await pg.evaluate('''() => {{
                const convs = [...document.querySelectorAll('[class*="conversation"], [class*="sessionItem"]')];
                const texts = convs.map(e => (e.innerText||'').trim()).filter(t => t.length > 0);
                return {{convCount: convs.length, textCount: texts.length,
                        loginBox: !!document.querySelector('[class*="login"]')}};
            }}''')
            print("会话列表校验:", info, flush=True)
            await ctx.storage_state(path=str(SESSION))
            names = sorted({{c["name"] for c in await ctx.cookies("https://www.douyin.com")}} & SESSION_COOKIES)
            print("登录态已保存:", names, flush=True)
            if info["textCount"] == 0:
                print("警告：cookie 已保存但会话列表为空，登录态可能不可用", flush=True)
        else:
            print("未检出登录 cookie", flush=True)
        await ctx.close()
        sys.exit(0 if ok else 1)

asyncio.run(main())
"""


def prune_cache_after_login() -> None:
    """login 的浏览器子进程可能还没完全退出，稍等再清缓存。"""
    deadline = time.time() + 20
    while time.time() < deadline:
        try:
            busy = any("msedge" in p.name().lower()
                       for p in PROFILE_DIR.rglob("*.exe"))
        except Exception:
            busy = False
        if not busy:
            break
        time.sleep(1)
    time.sleep(2)
    try:
        freed, files = prune_cache()
        if files:
            log(f"已清理缓存 {files} 个文件，释放 {freed / 1048576:.1f} MB")
    except Exception:
        pass


def cmd_login() -> int:
    STATE.mkdir(parents=True, exist_ok=True)
    f = ROOT / "_login_tmp.py"
    f.write_text(LOGIN_JS.format(root=str(ROOT)), encoding="utf-8")
    env = dict(os.environ)
    env["TMP"] = str(ROOT / ".tmp")
    env["TEMP"] = env["TMP"]
    env["PYTHONIOENCODING"] = "utf-8"
    try:
        code = subprocess.call([sys.executable, str(f)], env=env)
    finally:
        try:
            f.unlink()
        except Exception:
            pass
    prune_cache_after_login()
    return code


# ============ 调度 ============

def cmd_daemon() -> int:
    """等待式调度：等到今天的计划时刻 → 发一次 → 退出。"""
    STATE.mkdir(parents=True, exist_ok=True)

    if PID_FILE.exists():
        try:
            old = int(PID_FILE.read_text().strip())
            if old != os.getpid() and _pid_alive(old):
                log(f"已有实例在运行 (PID {old})，本次不重复启动")
                return 0
        except Exception:
            pass

    PID_FILE.write_text(str(os.getpid()), encoding="utf-8")
    log(f"调度进程启动 PID={os.getpid()}，计划 {load_config()['schedule']}")

    try:
        target = today_target()
        now = datetime.now()
        if target > now:
            wait = int((target - now).total_seconds())
            log(f"今天的目标时刻 {target:%H:%M}，先等待 {wait} 秒")
            while True:
                left = (target - datetime.now()).total_seconds()
                if left <= 0:
                    break
                time.sleep(min(left, 60))
            log(f"已到 {datetime.now():%H:%M}，开始执行")
            if not _pending_targets():
                log(f"今日已全部续过：{sorted(done_today())}，直接退出")
                return 0
        else:
            if not _pending_targets():
                log(f"今日已全部续过：{sorted(done_today())}，直接退出")
                return 0
            log(f"今日仍待处理：{_pending_targets()}")

        if not acquire_lock():
            log("另一实例在跑，跳过")
            return 0
        try:
            code = asyncio.run(run(mode="run", headless=True))
        finally:
            release_lock()
        log(f"本轮结束，退出码 {code}")
        return code
    except KeyboardInterrupt:
        log("被中断")
        return 130
    except Exception as e:
        log(f"异常 {type(e).__name__}: {e}")
        return 1
    finally:
        try:
            if PID_FILE.exists() and PID_FILE.read_text().strip() == str(os.getpid()):
                PID_FILE.unlink()
        except Exception:
            pass


def kill_daemon() -> None:
    if PID_FILE.exists():
        try:
            pid = int(PID_FILE.read_text().strip())
            if _pid_alive(pid):
                subprocess.run(["taskkill", "/PID", str(pid), "/F"],
                               capture_output=True)
                log(f"已停止调度进程 PID={pid}")
            PID_FILE.unlink()
        except Exception:
            pass


# ============ 自启 ============

def _startup_dir() -> Path:
    return Path(os.path.expandvars(
        r"%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup"))


def cmd_install() -> int:
    startup = _startup_dir()
    need = ("SparkAuto.vbs", "SparkAutoDaily.vbs")
    missing = [n for n in need if not (startup / n).exists()]
    if missing:
        log(f"缺少自启文件：{missing}")
        log(f"请在有写权限的终端里执行：")
        log(f'  powershell -NoProfile -ExecutionPolicy Bypass -File "{ROOT / "install.ps1"}"')
        return 1
    log(f"自启已就位：{list(need)}")
    log("配置：开机跑一次 + 每小时唤醒一次；到点发一次就退出")
    try:
        subprocess.Popen(["wscript.exe", str(startup / "SparkAuto.vbs")], close_fds=True)
        log("已唤醒调度进程")
    except Exception as e:
        log(f"唤醒失败：{e}")
    return 0


def cmd_uninstall() -> int:
    removed, failed = [], []
    for name in ("SparkAuto.vbs", "SparkAutoDaily.vbs", "SparkAutoDaemon.vbs"):
        p = _startup_dir() / name
        if p.exists():
            try:
                p.unlink()
                removed.append(name)
            except Exception as e:
                failed.append(f"{name}({e})")
    log(f"已移除自启项：{removed or '无'}")
    if failed:
        log(f"移除失败：{failed}")
    kill_daemon()
    return 0 if not failed else 1


def cmd_status() -> int:
    cfg = load_config()
    log(f"计划时刻：{cfg.get('schedule')}")
    try:
        log(f"今天的目标时刻：{today_target():%H:%M}")
    except Exception:
        pass
    log(f"登录态文件：{'存在' if SESSION.exists() else '缺失'}")
    if SESSION.exists():
        try:
            data = json.loads(SESSION.read_text(encoding="utf-8-sig"))
            ck = [c["name"] for c in data.get("cookies", []) if c["name"] in SESSION_COOKIES]
            log(f"session cookie：{sorted(set(ck)) or '无'}")
        except Exception as e:
            log(f"解析失败：{e}")
    log(f"目标好友：{load_targets()}")
    log(f"今日已发：{sorted(done_today()) or '无'}")
    if LOG_FILE.exists():
        try:
            tail = LOG_FILE.read_text(encoding="utf-8", errors="ignore").strip().splitlines()[-5:]
            log("最近日志：\n  " + "\n  ".join(tail))
        except Exception:
            pass
    return 0


def cmd_status_json() -> int:
    """给 GUI 用的状态输出：一行 JSON。"""
    cfg = load_config()
    targets = load_targets()
    done = done_today()
    today = datetime.now().strftime("%Y-%m-%d")
    sent_at: dict[str, str] = {}
    if LOG_FILE.exists():
        try:
            with open(LOG_FILE, encoding="utf-8", errors="ignore") as f:
                for line in f:
                    if not line.startswith(f"[{today}") or "SENT-OK" not in line:
                        continue
                    for part in line.split():
                        if part.startswith("target="):
                            sent_at[part[7:]] = line[1:20]
        except Exception:
            pass
    cookies: list[str] = []
    if SESSION.exists():
        try:
            data = json.loads(SESSION.read_text(encoding="utf-8-sig"))
            cookies = sorted({c["name"] for c in data.get("cookies", [])
                              if c["name"] in SESSION_COOKIES})
        except Exception:
            pass
    tail: list[str] = []
    if LOG_FILE.exists():
        try:
            tail = LOG_FILE.read_text(encoding="utf-8", errors="ignore").strip().splitlines()[-8:]
        except Exception:
            pass
    last_run = ""
    if LOG_FILE.exists():
        try:
            for line in reversed(LOG_FILE.read_text(encoding="utf-8", errors="ignore").strip().splitlines()):
                if "本轮结束" in line or "结束，退出码" in line:
                    last_run = line[1:20]
                    break
        except Exception:
            pass
    out = {
        "now": f"{datetime.now():%Y-%m-%d %H:%M:%S}",
        "schedule": cfg.get("schedule") or [],
        "targets": [{"name": t, "done": t in done, "sentAt": sent_at.get(t, "")} for t in targets],
        "doneCount": sum(1 for t in targets if t in done),
        "total": len(targets),
        "sessionExists": SESSION.exists(),
        "cookies": cookies,
        "lastRun": last_run,
        "logTail": tail,
        "root": str(ROOT),
    }
    print(json.dumps(out, ensure_ascii=False))
    return 0


# ============ 入口 ============

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", nargs="?", default="run",
                    choices=["run", "check", "login", "status", "statusjson",
                             "friendsjson", "sendall", "cache", "install", "uninstall", "daemon"])
    ap.add_argument("--headed", action="store_true", help="显示浏览器窗口")
    args = ap.parse_args()

    if args.cmd == "login":
        sys.exit(cmd_login())
    if args.cmd == "install":
        sys.exit(cmd_install())
    if args.cmd == "uninstall":
        sys.exit(cmd_uninstall())
    if args.cmd == "daemon":
        sys.exit(cmd_daemon())
    if args.cmd == "status":
        sys.exit(cmd_status())
    if args.cmd == "statusjson":
        sys.exit(cmd_status_json())
    if args.cmd == "friendsjson":
        sys.exit(cmd_friends_json())

    if args.cmd == "cache":
        freed, files = prune_cache()
        log(f"清理缓存：{files} 个文件，释放 {freed / 1048576:.1f} MB")
        sys.exit(0)

    if not acquire_lock():
        log("已有实例在运行，跳过本次")
        sys.exit(0)
    try:
        code = asyncio.run(run(mode=args.cmd, headless=not args.headed))
    finally:
        release_lock()
    log(f"结束，退出码 {code}")
    sys.exit(code)


if __name__ == "__main__":
    main()
