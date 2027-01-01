# -*- coding: utf-8 -*-
"""
新华网「习近平」相关新闻监测脚本（钉钉实时提醒版）
==================================================
功能：7×24 小时定时抓取新华网首页 + 指定的公众号 RSS，一旦发现【新增/更新】内容，
      立刻通过【钉钉机器人】推送到手机。
      - 节奏：全天 7×24 小时每 10 分钟一次
      - 网页源：字符串按全局关键词（默认「习近平」）过滤；
                字典可单独设 keywords=None（全量提醒）与 article_only=True（排除导航）
      - 公众号源：每个 RSS 可单独设关键词，不设则所有新文章都提醒

【与原脚本的区别】
    原脚本：监测 Ktown4u 商品是否从「缺货」变为「有货」。
    本脚本：监测新闻页面的「新增条目」，用标题去重，只推送新出现的新闻，
            避免每次刷新都把同一批旧新闻重复刷屏。

【使用说明】
    1. 常驻运行（推荐）：
         python xinhua_news_monitor.py --loop
    2. 单次检查：
         python xinhua_news_monitor.py
    3. 只打印、不发送钉钉（调试用）：
         python xinhua_news_monitor.py --dry-run

【钉钉机器人安全设置（重要）】
    群设置 -> 智能群助手 -> 添加机器人 -> 自定义 -> 复制 Webhook 地址。
    安全设置里请选择「自定义关键词」并填入：习近平
    （若沿用原「EXO」机器人而不改设置，请把下方 dingtalk_keyword 改成 EXO，
      否则消息会被钉钉拦截，返回 errcode=310000）
"""

import json
import os
import random
import re
import sys
import time
import traceback
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

# ============ 需要你修改的配置（本地常驻运行使用） ============
CONFIG = {
    # 【钉钉机器人 Webhook 地址】沿用原脚本的通道，可自行替换
    # 云端部署时可用环境变量 DINGTALK_WEBHOOK 覆盖（存 GitHub Secrets 更安全）
    "dingtalk_webhook": os.environ.get(
        "DINGTALK_WEBHOOK",
        "https://oapi.dingtalk.com/robot/send?access_token=2668f2404ba35d9749edf9951efe25197fa71abd98ca0e35377e6014ac593ebf",
    ),
    # 钉钉机器人安全设置的「自定义关键词」，消息中会强制包含它以防被拦截
    # 注意：需与钉钉群机器人后台填写的关键词保持一致
    "dingtalk_keyword": "习近平",
    # 要监测的新闻网页（可填多个）
    # 支持两种写法：
    #   1) 字符串：用下方全局 keywords（"习近平"）过滤，如新华网
    #   2) 字典：可单独设 name / keywords（None=全量提醒）/ article_only（过滤导航）
    "pages": [
        "https://www.xinhuanet.com/",  # 新华网首页（按「习近平」过滤）
        {
            "name": "新华网·习近平报道专集",
            "url": "https://www.news.cn/politics/leaders/xijinping/index.htm",
            "keywords": None,          # 专集本身就是习近平报道，全量提醒
            "article_only": True,      # 只取文章页，排除栏目/导航
        },
        {
            "name": "国务院港澳事务办公室",
            "url": "https://www.hmo.gov.cn/",
            "keywords": None,          # 全量：该官网每篇新文章都提醒
            "article_only": True,      # 只取文章页，排除栏目/导航
        },
        {
            "name": "中国政府网·头条",
            "url": "https://www.gov.cn/toutiao/",
            "keywords": None,          # 全量：头条栏目每篇新文章都提醒
            "article_only": True,      # 只取文章页，排除栏目/导航
        },
    ],
    # 百家号作者主页（通过动态 JSON 接口读取，非静态 HTML）
    # 说明：百度对 GitHub Actions 海外机房 IP 有硬性封禁（返回 /(ㄒoㄒ)/~~ 拦截页），
    #       故云端默认留空。若将来在国内 IP 环境运行，把下面一项取消注释即可启用：
    #       {"name": "新华社·百家号",
    #        "url": "https://author.baidu.com/home?from=bjh_article&app_id=1582378850174815",
    #        "uk": "oNSw98gLRutvF-4v-Fiu3w", "keywords": ["习近平"]}
    "baijiahao_sources": [],
    # 新华社 App 时政频道（加密私有接口，由同目录 xinhua_app_fetch.js 抓取）
    # GitHub Actions 云端 IP 实测可直连，发稿通常早于新华网网页；
    # 仅推标题含「习近平」的稿件（与钉钉安全关键词一致），避免噪声
    "xinhua_app": {
        "enabled": True,
        "name": "新华社App·要闻时政学习",
        "cid": "25295",  # 要闻(470)+时政(25295)两栏目
        "keywords": ["习近平", "总书记"],
    },
    # 要监测的公众号 RSS 地址（可填多个）
    # 微信公众号无公开列表页，需先用第三方服务转成 RSS 地址后填在这里
    # 每一项格式：{"name": 显示名称, "url": RSS地址, "keywords": 关键词列表或None}
    #   keywords 为 None 表示该公众号所有新文章都提醒；填了则只提醒标题含关键词的文章
    "rss_feeds": [
        # {"name": "某公众号", "url": "https://.../feed.xml", "keywords": None},
    ],
    # 关注的新闻关键词（标题中命中任意一个即视为相关新闻）
    "keywords": [
        "习近平",
    ],
    # 监测间隔（秒）：480 = 8 分钟（全天 7×24 统一节奏）
    "check_interval_seconds": 480,
    "night_interval_seconds": 480,
    # 全天 7×24 小时均为有效监测时段，每 10 分钟一次
    "active_start_hour": 0,
    "active_end_hour": 24,
    # 首次运行时是否把当前已存在的新闻也推送一遍
    # False = 只建立基线不推送（推荐，避免启动瞬间刷屏）；True = 首次也推送
    "notify_on_first_run": False,
    # 状态记录文件，记住已通知过的新闻标题，避免重复提醒
    "state_file": os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "xinhua_news_state.json"
    ),
    # 状态文件中最多保留多少条历史标题（防止文件无限变大）
    "max_stored_items": 3000,  # 扩容避免常驻首页旧闻的key被滚动裁剪挤出后重复推送
}

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
    "Accept-Language": "zh-CN,zh;q=0.9,en-US;q=0.8,en;q=0.7",
}


def load_state():
    if os.path.exists(CONFIG["state_file"]):
        try:
            with open(CONFIG["state_file"], "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}
    return {}


def fetch_main_state_titles():
    """读取主仓库最新去重状态，返回主仓库已推送过的标题集合。
    仅在设置了 MAIN_STATE_TOKEN 时生效；读取失败时静默返回空集，
    确保备份仓库在主仓库不可用时仍能独立兜底运行。
    """
    token = os.environ.get("MAIN_STATE_TOKEN", "")
    if not token:
        return set()
    try:
        import base64 as _b64
        import urllib.request
        url = "https://api.github.com/repos/865042254-create/expert-fiesta/contents/xinhua_news_state.json"
        req = urllib.request.Request(url, headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "User-Agent": "news-monitor-backup",
        })
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = json.loads(resp.read().decode())
        main_state = json.loads(_b64.b64decode(data["content"]).decode("utf-8"))
        titles = set(main_state.get("seen_titles", []))
        print(f"[主仓库状态] 已同步 {len(titles)} 条主仓库已推送标题，避免重复推送")
        return titles
    except Exception as e:
        print(f"[主仓库状态] 读取失败，备份将独立运行：{e}")
        return set()


def save_state(state):
    with open(CONFIG["state_file"], "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)


def fetch_page(url, retries=3):
    last_err = None
    for attempt in range(1, retries + 1):
        try:
            resp = requests.get(url, headers=HEADERS, timeout=30)
            resp.raise_for_status()
            # 新华网为 UTF-8，优先按 UTF-8 解码，避免 apparent_encoding 误判导致乱码
            try:
                resp.content.decode("utf-8")
                resp.encoding = "utf-8"
            except UnicodeDecodeError:
                resp.encoding = resp.apparent_encoding or "utf-8"
            return resp.text
        except requests.RequestException as e:
            last_err = e
            print(
                f"  [第{attempt}次请求失败，{'准备重试' if attempt < retries else '放弃'}] {e}"
            )
            if attempt < retries:
                time.sleep(3)
    raise last_err


def normalize_title(title):
    """标题归一化，用于去重（去首尾空白与多余空格）"""
    return " ".join(title.split())


def dedup_key(title):
    """去重键：剥离常见媒体前缀与标点，避免同一新闻因标题写法变化被重复推送。
    仅用于去重比对与状态存储，不影响推送到钉钉的展示标题。
    """
    t = " ".join(title.split())
    prefixes = (
        # 注意：刻意不剥离「新华社快讯」，让「快讯」二字留在去重键里，
        # 使无正文的快讯与有正文的正式稿分开去重、各自都能推送
        "新华社消息丨", "新华社消息|", "新华社消息｜",
        "新华社述评丨", "新华社述评｜", "新华述评丨", "新华述评｜", "新华时评丨", "新华时评｜", "新华时评：", "新华时评",
        "新华社电：", "新华社电｜", "新华社电", "新华社记者", "新华社", "中新网：", "中新社：",
    )
    changed = True
    while changed:
        changed = False
        for p in prefixes:
            if t.startswith(p):
                t = t[len(p):].strip()
                changed = True
                break
    # 去除所有空白与标点/符号，仅保留文字与数字（Unicode 下汉字属 \w）
    t = re.sub(r"[\s\W_丨]+", "", t, flags=re.UNICODE)
    return t.lower()


def is_valid_href(href):
    if not href:
        return False
    low = href.strip().lower()
    return not (low.startswith("javascript:") or low == "#" or low.startswith("data:"))


def is_article_link(link):
    """粗判是否为文章页（含日期路径或文章型后缀），排除栏目/首页/友情链接"""
    low = link.lower()
    if re.search(r"/index\.(shtml|htm|html)$", low):
        return False
    # 港澳办等：/2026/12/23/ARTIxxxx.shtml
    if re.search(r"/20\d{2}/\d{2}/\d{2}/", low):
        return True
    # 国台办等：/topone/202612/t20261210_12829087.htm
    if re.search(r"/20\d{4}/t20\d{6}_\d+\.(shtml|htm|html)$", low):
        return True
    if re.search(r"/arti[a-z0-9]+\.(shtml|htm|html)$", low):
        return True
    # 新华网领导人专集：/20261223/<hash>/c.html
    if re.search(r"/20\d{6}/[a-z0-9]+/c\.html$", low):
        return True
    # 中国政府网：/yaowen/liebiao/202612/content_7089717.htm、/home/toutu/202612/content_xxx.htm
    if re.search(r"/20\d{4}/content_\d+\.(shtml|htm|html)$", low):
        return True
    return False


def extract_news(
    html, base_url, keywords=None, article_only=False, min_title_len=6, max_title_len=80
):
    """从网页提取新闻，返回 [(标题, 绝对链接), ...]（按标题去重）
    keywords: None 表示不过滤（全量），否则只保留标题命中关键词的条目
    article_only: True 时只保留文章型链接（排除栏目页/导航）
    min/max_title_len: 过滤过短的导航词与过长的正文摘要
    """
    soup = BeautifulSoup(html, "html.parser")
    by_link = {}  # 按链接去重：同一篇文章的「标题+摘要」只保留一条

    for a in soup.find_all("a", href=True):
        # 标题优先取标签文本，其次取 title / alt 属性（兼容图片新闻）
        title = a.get_text(" ", strip=True)
        if not title:
            img = a.find("img")
            title = a.get("title") or (img.get("alt", "") if img else "")
        title = normalize_title(title)
        if not title or len(title) < min_title_len or len(title) > max_title_len:
            continue
        # 跳过纯日期、纯数字等无意义文本（常见于列表页的日期栏）
        if re.fullmatch(r"[\d\s\-/\.年月日:：]+", title):
            continue
        if not is_valid_href(a["href"]):
            continue

        link = urljoin(base_url, a["href"])
        if article_only and not is_article_link(link):
            continue
        if keywords is not None and not any(kw in title for kw in keywords):
            continue

        # 同一链接优先保留更完整、更像标题的那个
        prev = by_link.get(link)
        if prev is None or len(title) > len(prev):
            by_link[link] = title

    return [(title, link) for link, title in by_link.items()]


def extract_rss_news(xml_text, keywords=None):
    """解析 RSS 2.0 / Atom，返回 [(标题, 链接), ...]（按标题去重）
    keywords 为 None 时返回全部条目，否则只保留标题命中关键词的条目
    """
    root = ET.fromstring(xml_text)
    results = {}

    # RSS 2.0 / RSS 1.0：<item>
    items = root.findall(".//item")
    for item in items:
        title = normalize_title(item.findtext("title") or "")
        link = (item.findtext("link") or "").strip()
        if title and link and is_valid_href(link):
            if keywords is None or any(kw in title for kw in keywords):
                results[title] = link

    # Atom：<entry>，链接在 <link href="...">
    ns = {"a": "http://www.w3.org/2005/Atom"}
    for entry in root.findall(".//a:entry", ns):
        title = normalize_title(entry.findtext("a:title", default="", namespaces=ns))
        link = ""
        for link_el in entry.findall("a:link", ns):
            href = (link_el.get("href") or "").strip()
            if href:
                link = href
                break
        if title and link and is_valid_href(link):
            if keywords is None or any(kw in title for kw in keywords):
                results[title] = link

    return list(results.items())


def fetch_baijiahao_news(uk, keywords=None, num=10, retries=3):
    """读取百家号作者主页的动态文章接口，返回 [(标题, 链接), ...]。
    关键：请求必须用移动端 UA 且不带 otherext / foe_id，否则触发百度 foe 风控。
    """
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
            "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 "
            "Mobile/15E148 Safari/604.1"
        ),
        "Referer": "https://author.baidu.com/home?from=bjh_article&app_id=1582378850174815",
        "Accept": "application/json, text/plain, */*",
    }
    params = {
        "type": "newhome",
        "action": "dynamic",
        "format": "json",
        "tab": "article",
        "num": num,
        "uk": uk,
        "source": "pc",
    }
    last_err = None
    for attempt in range(1, retries + 1):
        try:
            resp = requests.get(
                "https://mbd.baidu.com/webpage",
                params=params,
                headers=headers,
                timeout=20,
            )
            resp.raise_for_status()
            data = resp.json().get("data") or {}
            if (data.get("foe") or {}).get("is_need_foe"):
                print("  [百家号] 触发 foe 风控验证，本次跳过该源")
                return []
            results = {}
            for item in data.get("list") or []:
                md = item.get("itemData") or {}
                title = normalize_title(md.get("title") or "")
                link = (md.get("url") or "").strip()
                if not title or not link or not is_valid_href(link):
                    continue
                if keywords is not None and not any(kw in title for kw in keywords):
                    continue
                prev = results.get(link)
                if prev is None or len(title) > len(prev):
                    results[link] = title
            return list(results.items())
        except Exception as e:
            last_err = e
            if attempt < retries:
                time.sleep(2)
    raise last_err


def fetch_xinhua_app_news(cfg):
    """调用同目录 Node 抓取器读取新华社 App 要闻、时政、学习三栏目，返回 [(标题, 链接), ...]。
    Node 仅用内置 crypto 实现 3DES-ECB 解密，GitHub Actions runner 自带 Node，无需额外依赖。
    """
    import subprocess

    js_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "xinhua_app_fetch.js")
    r = subprocess.run(
        ["node", js_path, str(cfg.get("cid", "25295"))],
        capture_output=True,
        text=True,
        timeout=45,
    )
    if r.returncode != 0:
        raise RuntimeError("node 抓取器失败: " + (r.stderr or "").strip()[:200])
    data = json.loads(r.stdout.strip())
    kw = cfg.get("keywords")
    results = {}
    for it in data:
        title = normalize_title(it.get("title") or "")
        link = (it.get("url") or "").strip()
        if not title or not link or not is_valid_href(link):
            continue
        if kw is not None and not any(k in title for k in kw):
            continue
        prev = results.get(link)
        if prev is None or len(title) > len(prev):
            results[link] = title
    return [(t, l) for l, t in results.items()]


def send_dingtalk_notification(news_items):
    """通过钉钉 Webhook 机器人发送群消息（多条新闻合并为一条，避免刷屏）"""
    webhook_url = CONFIG["dingtalk_webhook"]
    keyword = CONFIG["dingtalk_keyword"]

    if not webhook_url or webhook_url.startswith("在这里贴入"):
        print("[警告] 尚未配置钉钉机器人 Webhook 地址，无法发送通知。")
        return

    lines = [
        f"【{keyword}相关新闻更新提醒·备份2】",
        "",
        f"📢 检测到 {len(news_items)} 条新增内容：",
        "",
    ]
    for idx, (title, link, source) in enumerate(news_items, 1):
        lines.append(f"{idx}. [{source}] {title}")
        lines.append(f"   🔗 {link}")
        lines.append("")
    lines.append(f"⏰ 检测时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")

    message_data = {
        "msgtype": "text",
        "text": {"content": "\n".join(lines)},
    }
    headers = {"Content-Type": "application/json;charset=utf-8"}

    try:
        response = requests.post(
            webhook_url, data=json.dumps(message_data), headers=headers, timeout=15
        )
        res_json = response.json()
        if res_json.get("errcode") == 0:
            print(f"[钉钉已送达] {len(news_items)} 条新增新闻")
        else:
            print(
                f"[钉钉发送失败] 错误码: {res_json.get('errcode')}, "
                f"错误信息: {res_json.get('errmsg')}"
            )
            print(
                f"👉 提示：请检查钉钉机器人安全设置的自定义关键词是否为「{keyword}」"
                f"（若为旧机器人，可把 CONFIG['dingtalk_keyword'] 改为 EXO）。"
            )
    except Exception as e:
        print(f"[钉钉请求出错] {e}")


def is_active_hours(now):
    """判断当前时刻是否处于每日有效监测时段内（含起始、不含结束）"""
    start = CONFIG["active_start_hour"]
    end = CONFIG["active_end_hour"]
    return start <= now.hour < end


def seconds_until_active_start(now):
    """计算到下一个有效时段开始的等待秒数"""
    start = CONFIG["active_start_hour"]
    target = now.replace(hour=start, minute=0, second=0, microsecond=0)
    if target <= now:
        # 今天时段已开始/已过，等待明天同一时刻
        target += timedelta(days=1)
    return max((target - now).total_seconds(), 1)


def seconds_until_active_end(now):
    """计算到当前有效时段结束的剩余秒数"""
    end = CONFIG["active_end_hour"]
    if end >= 24:
        target = (now + timedelta(days=1)).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
    else:
        target = now.replace(hour=end, minute=0, second=0, microsecond=0)
    return max((target - now).total_seconds(), 1)


def run_once(state, dry_run=False):
    now = datetime.now()
    is_first_run = not state.get("initialized", False)

    # 已通知过的标题集合
    seen = {dedup_key(t) for t in state.get("seen_titles", [])}
    seen |= {dedup_key(t) for t in fetch_main_state_titles()}  # 主仓库已推送的标题直接跳过
    new_items = []
    total_matched = 0

    # 0) 新华社 App 要闻/时政/学习（优先执行，抢先以 App 链接推送；明文接口，经 Node 抓取器）
    app_cfg = CONFIG.get("xinhua_app", {})
    if app_cfg.get("enabled"):
        name = app_cfg.get("name") or "新华社App·要闻时政学习"
        try:
            items = fetch_xinhua_app_news(app_cfg)
            total_matched += len(items)
            print(
                f"[{now.strftime('%Y-%m-%d %H:%M:%S')}] [新华社App] {name} "
                f"-> 命中 {len(items)} 条"
            )
            for title, link in items:
                # App 源按文章 docid 去重：同一标题不同 docid（如快讯/正式稿、
                # 贺词多版本）视为不同稿件，各自都能推送，避免漏推有正文的正式稿
                m = re.search(r"/share/(\d+)", link) or re.search(r"docid=(\d+)", link)
                key = ("appdoc" + m.group(1)) if m else dedup_key(title)
                if key not in seen:
                    new_items.append((title, link, name))
                    seen.add(key)
        except Exception as e:
            print(f"[新华社App请求出错] {name} -> {e}")

    # 1) 网页源：字符串按全局关键词过滤；字典可单独设 keywords / article_only
    for page_cfg in CONFIG["pages"]:
        if isinstance(page_cfg, str):
            page = page_cfg
            name, kw, article_only = "新华网", CONFIG["keywords"], False
        else:
            page = page_cfg["url"]
            name = page_cfg.get("name") or page
            kw = page_cfg.get("keywords", CONFIG["keywords"])
            article_only = page_cfg.get("article_only", False)
        try:
            html = fetch_page(page)
            news = extract_news(html, page, keywords=kw, article_only=article_only)
            total_matched += len(news)
            print(
                f"[{now.strftime('%Y-%m-%d %H:%M:%S')}] [网页] {name} "
                f"-> 命中 {len(news)} 条"
            )
            for title, link in news:
                key = dedup_key(title)
                if key not in seen:
                    new_items.append((title, link, name))
                    seen.add(key)
        except requests.RequestException as e:
            print(f"[请求出错] {name} -> {e}")
        except Exception:
            print(f"[未知错误] {name}")
            traceback.print_exc()

    # 2) 公众号 RSS 源：keywords=None 时全量提醒，否则按关键词过滤
    for feed in CONFIG["rss_feeds"]:
        name = feed.get("name") or feed["url"]
        url = feed["url"]
        kw = feed.get("keywords")
        try:
            xml_text = fetch_page(url)
            items = extract_rss_news(xml_text, kw)
            total_matched += len(items)
            print(
                f"[{now.strftime('%Y-%m-%d %H:%M:%S')}] [公众号] {name} "
                f"-> 命中 {len(items)} 条"
            )
            for title, link in items:
                key = dedup_key(title)
            if key not in seen:
                    new_items.append((title, link, name))
                    seen.add(key)
        except requests.RequestException as e:
            print(f"[请求出错] {name} -> {e}")
        except ET.ParseError as e:
            print(f"[RSS解析出错] {name} -> {e}（请检查 RSS 地址是否有效）")
        except Exception:
            print(f"[未知错误] {name}")
            traceback.print_exc()

    # 3) 百家号作者主页源（动态 JSON 接口）
    for bjh in CONFIG.get("baijiahao_sources", []):
        name = bjh.get("name") or "百家号"
        kw = bjh.get("keywords")
        try:
            items = fetch_baijiahao_news(bjh["uk"], kw)
            total_matched += len(items)
            print(
                f"[{now.strftime('%Y-%m-%d %H:%M:%S')}] [百家号] {name} "
                f"-> 命中 {len(items)} 条"
            )
            for title, link in items:
                key = dedup_key(title)
                if key not in seen:
                    new_items.append((title, link, name))
                    seen.add(key)
        except Exception as e:
            print(f"[百家号请求出错] {name} -> {e}")

    # 首次运行且不推送时，仅记录基线
    if is_first_run and not CONFIG["notify_on_first_run"]:
        print(
            f"[首次运行] 已建立基线，记录 {len(seen)} 条新闻，本次不发送钉钉通知。"
        )
        new_items = []

    if new_items:
        print(f"[发现 {len(new_items)} 条新增内容]")
        for title, link, source in new_items:
            print(f"  + [{source}] {title}\n    {link}")
        if dry_run:
            print("[dry-run 模式] 仅打印，不发送钉钉消息。")
        else:
            send_dingtalk_notification(new_items)
    else:
        print("[无新增相关新闻]")

    # 裁剪历史记录，避免状态文件无限增长
    ordered = list(seen)
    if len(ordered) > CONFIG["max_stored_items"]:
        ordered = ordered[-CONFIG["max_stored_items"] :]

    state["seen_titles"] = ordered
    state["initialized"] = True
    state["last_checked"] = datetime.now().isoformat(timespec="seconds")
    state["last_matched_count"] = total_matched
    save_state(state)


def main():
    loop_mode = "--loop" in sys.argv
    dry_run = "--dry-run" in sys.argv
    state = load_state()

    start = CONFIG["active_start_hour"]
    end = CONFIG["active_end_hour"]
    day_min = CONFIG["check_interval_seconds"] // 60
    night_min = CONFIG["night_interval_seconds"] // 60
    if day_min == night_min:
        schedule_desc = f"7×24 小时全天每 {day_min} 分钟监测一次"
    else:
        schedule_desc = (
            f"7×24 小时监测：白天每 {day_min} 分钟一次，夜间每 {night_min} 分钟一次"
        )

    if loop_mode:
        print("新华网新闻监测脚本启动（常驻模式 - 钉钉推送版）")
        print(
            f"监测 {len(CONFIG['pages'])} 个网页 + {len(CONFIG['rss_feeds'])} 个 RSS 源，"
            f"默认关键词：{'、'.join(CONFIG['keywords'])}，{schedule_desc}"
        )
        if dry_run:
            print("[dry-run 模式] 将只打印，不发送钉钉消息。")
        while True:
            run_once(state, dry_run=dry_run)

            now = datetime.now()
            is_day = is_active_hours(now)
            base = (
                CONFIG["check_interval_seconds"]
                if is_day
                else CONFIG["night_interval_seconds"]
            )
            # 随机波动几秒，降低被目标站点限流/封 IP 的风险
            sleep_time = max(base + random.randint(-5, 5), 10)
            # 截断到时段边界，保证到 24:00 切夜间节奏、到 07:00 切回白天节奏
            boundary = (
                seconds_until_active_end(now)
                if is_day
                else seconds_until_active_start(now)
            )
            if sleep_time >= boundary:
                sleep_time = boundary
                print(
                    f"[{now.strftime('%Y-%m-%d %H:%M:%S')}] 即将切换监测节奏，"
                    f"{sleep_time / 60:.1f} 分钟后调整间隔"
                )
            time.sleep(sleep_time)
    else:
        print("新华网新闻监测脚本启动（单次运行模式）")
        run_once(state, dry_run=dry_run)


if __name__ == "__main__":
    main()
