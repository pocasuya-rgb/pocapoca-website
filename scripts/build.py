#!/usr/bin/env python3
"""Build the Pocapoca Story Village website into _site/.

What it does
  1. Copies the static site (site/) into _site/.
  2. Reads the Firstory RSS feed and writes _site/data/podcast.json
     (title, date, length, cover, audio, YouTube link, illustrations).
  3. Copies each episode's illustrations from "podcast插畫/<EP folder>/"
     into _site/pod/<EP folder>/, resized for the web.
  4. Writes _site/404.html, which forwards old Wix links and short links
     such as /ep185 to the right episode.

Run locally:  python3 scripts/build.py
Needs:        Pillow (pip install pillow)
"""
import email.utils
import html
import json
import os
import re
import shutil
import sys
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

from episode_keys import episode_keys
from colors import to_srgb

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SITE_SRC = os.path.join(ROOT, "site")
OUT = os.path.join(ROOT, "_site")
POD_SRC = os.path.join(ROOT, "podcast插畫")
RSS_URL = "https://feed.firstory.me/rss/user/cklabznee4z8p08728tgfauzn"
ITUNES = "{http://www.itunes.com/dtds/podcast-1.0.dtd}"
IMG_EXT = (".jpg", ".jpeg", ".png", ".webp", ".gif")
VID_EXT = (".mp4",)  # short silent animations; shown muted and looping so they never interrupt the podcast
MAX_SIDE = 2400      # full-screen viewer
MID_SIDE = 1400      # inside the episode window


def load_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return default


def fetch_rss():
    req = urllib.request.Request(RSS_URL, headers={"User-Agent": "pocapoca-site-builder"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read()


def clean_desc(raw):
    """Episode text for the site: full story introduction with its line breaks,
    links kept (the site makes them clickable); without old promo blocks, sponsor notes or the social-media footer."""
    def _a(m):   # keep the address of a link: "博客來 <a href=X>X</a>" -> "博客來 X"
        href, inner = m.group(1), re.sub(r"<[^>]+>", "", m.group(2)).strip()
        return href if (not inner or inner in href or href in inner) else f"{inner} {href}"
    text = re.sub(r'(?is)<a\s[^>]*href=["\']([^"\']+)["\'][^>]*>(.*?)</a>', _a, raw or "")
    text = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</li>", "\n", text)
    text = re.sub(r"<[^>]+>", "", text)
    text = html.unescape(text).replace("\xa0", " ")
    # drop sponsor blocks that end with "—— 以上為 … 廣告 ——"
    text = re.sub(r"^.*?以上為[^—]*廣告\s*——\s*", "", text, flags=re.S)
    # drop a promo block at the top (e.g. 桌曆預購) that ends with a line of dashes
    m = re.search(r"[—―－-]{6,}", text)
    if m and re.search(r"預購|廣告|贊助|團購|優惠|開跑", text[:m.start()]):
        text = text[m.end():]
    # cut at the first link/footer marker (one right at the very start is a heading, not the footer)
    for m in re.finditer(r"✨|📺|☕|村莊FB|故事插畫|插畫連結|Powered by|YouTube版本|YouTube影片版|《動物村莊", text):
        if text[:m.start()].strip():
            text = text[:m.start()]
            break
    text = re.sub(r"📖\s*本集故事介紹\s*[:：]\s*", "", text)
    lines = [re.sub(r"[ \t\u3000]+", " ", ln).strip() for ln in text.split("\n")]
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    return text


YT_FEED = "https://www.youtube.com/feeds/videos.xml?channel_id=UC4ErmW38TjVICSTMydcmmJw"
_YT_TAGS = re.compile(r"Poca村長的故事時間|兒童睡前故事|兒童故事|睡前故事|小河童日記|喬弗瑞先生的冒險筆記|"
                      r"Chinese stories|新年故事|節慶故事|聖誕故事|萬聖節故事|端午節故事|^繪本$|^20\d\d$|"
                      r"^中秋節$|^端午節$|^清明節$|^中元節$|念信單元|聽眾來信|故事回顧|藍色的旅程")


def _core(text):
    text = re.sub(r"[\s　！!？?。．・·、，,：:（）()「」『』~～\-—–]", "", text)
    return text.lower()


def fill_youtube_from_channel(eps):
    """New episodes often have no YouTube link in the Firstory text. Look at the
    newest videos on the YouTube channel and link the one with the same story title."""
    try:
        req = urllib.request.Request(YT_FEED, headers={"User-Agent": "pocapoca-site-builder"})
        with urllib.request.urlopen(req, timeout=30) as r:
            root = ET.fromstring(r.read())
    except Exception as exc:
        print(f"  ! YouTube channel not read: {exc}")
        return
    ns = {"a": "http://www.w3.org/2005/Atom", "yt": "http://www.youtube.com/xml/schemas/2015"}
    videos = []
    for en in root.findall("a:entry", ns):
        title = en.findtext("a:title", "", ns)
        vid = en.findtext("yt:videoId", "", ns)
        if re.search(r"連續聽|BGM|音樂", title):
            continue
        parts = [p.strip() for p in re.split(r"[｜|]", title) if p.strip() and not _YT_TAGS.search(p.strip())]
        if parts and vid:
            videos.append((_core(parts[0]), vid))
    for e in eps:
        if e["yt"]:
            continue
        t = re.sub(r"^EP\s*\d+\s*", "", e["title"], flags=re.I)
        t = re.sub(r"^(小河童日記|小河童|喬弗瑞先生的冒險筆記)\s*[：:]\s*", "", t)
        t = re.sub(r"[（(][^）)]*(繪本|節慶派對|系列)[^）)]*[）)]\s*$", "", t)
        c = _core(t)
        for vc, vid in videos:
            if vc and (vc == c or (len(vc) >= 3 and (vc in c or c in vc))):
                e["yt"] = vid
                break


def parse_rss(xml_bytes, overrides):
    root = ET.fromstring(xml_bytes)
    items = root.find("channel").findall("item")
    eps = []
    for it in items:
        title = (it.findtext("title") or "").strip()
        desc_raw = it.findtext("description") or ""
        pub = email.utils.parsedate_to_datetime(it.findtext("pubDate"))
        date = pub.strftime("%Y-%m-%d")
        dur = it.findtext(ITUNES + "duration") or "0"
        try:
            if ":" in dur:
                parts = [int(p) for p in dur.split(":")]
                dur = sum(v * 60 ** i for i, v in enumerate(reversed(parts)))
            else:
                dur = int(float(dur))
        except ValueError:
            dur = 0
        link = it.findtext("link") or ""
        story = link.rstrip("/").split("/")[-1]
        img_el = it.find(ITUNES + "image")
        cover = img_el.get("href") if img_el is not None else ""
        enc = it.find("enclosure")
        audio = enc.get("url") if enc is not None else ""
        m = re.search(r"pocapocastoryvillage\.com(/[^\s\"<'）)]+)", desc_raw)
        slug = urllib.parse.unquote(html.unescape(m.group(1))).strip() if m else ""
        m = re.search(r"(?:youtu\.be/|youtube\.com/watch\?v=)([\w-]{11})", desc_raw)
        yt = m.group(1) if m else ""
        eps.append({"title": title, "date": date, "dur": dur, "slug": slug, "story": story,
                    "desc": clean_desc(desc_raw), "cover": cover, "audio": audio, "yt": yt})
    # YouTube links that show up in more than one episode are usually links to
    # some other episode, so keep only the ones that are unique.
    counts = {}
    for e in eps:
        if e["yt"]:
            counts[e["yt"]] = counts.get(e["yt"], 0) + 1
    for e in eps:
        if e["yt"] and counts[e["yt"]] > 1:
            e["yt"] = ""
    fill_youtube_from_channel(eps)
    keys = episode_keys([(e["title"], e["date"]) for e in eps])
    for e, k in zip(eps, keys):
        e["key"] = k
        e.update(overrides.get(k, {}))
    return eps


def is_blank(im):
    """True for an almost single-colour picture (an empty page background)."""
    from PIL import ImageStat
    t = im.convert("RGB")
    t.thumbnail((64, 64))
    return sum(ImageStat.Stat(t).stddev) / 3 < 8


def copy_gallery(key):
    """Resize images in podcast插畫/<key>/ into _site/pod/<key>/ and return their paths."""
    src = os.path.join(POD_SRC, key)
    if not os.path.isdir(src):
        return []
    files = sorted(f for f in os.listdir(src) if f.lower().endswith(IMG_EXT + VID_EXT) and not f.startswith("."))
    if not files:
        return []
    from PIL import Image, ImageOps
    dst = os.path.join(OUT, "pod", key)
    os.makedirs(dst, exist_ok=True)
    out = []
    i = 0
    for f in files:
        try:
            if f.lower().endswith(VID_EXT):
                i += 1
                name = f"{i:02d}.mp4"
                shutil.copyfile(os.path.join(src, f), os.path.join(dst, name))
                out.append(f"pod/{urllib.parse.quote(key)}/{name}")
                continue
            im = Image.open(os.path.join(src, f))
            if is_blank(im):   # plain page background picked up from Wix, not an illustration
                print(f"  - skipped blank background {key}/{f}")
                continue
            i += 1
            name = f"{i:02d}.jpg"
            im = to_srgb(ImageOps.exif_transpose(im))   # CMYK etc. -> correct sRGB colours
            im.thumbnail((MAX_SIDE, MAX_SIDE), Image.LANCZOS)
            im.save(os.path.join(dst, name), quality=84, optimize=True, progressive=True)
            mid = im.copy()
            mid.thumbnail((MID_SIDE, MID_SIDE), Image.LANCZOS)
            mid.save(os.path.join(dst, f"{i:02d}-m.jpg"), quality=82, optimize=True, progressive=True)
            out.append(f"pod/{urllib.parse.quote(key)}/{name}")
        except Exception as exc:  # keep building even if one file is broken
            print(f"  ! skipped {key}/{f}: {exc}", file=sys.stderr)
    return out


REDIRECT_PAGE = """<!doctype html>
<html lang="zh-Hant"><head><meta charset="utf-8">
<title>Pocapoca 故事村</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<script>
(function(){
  var MAP = __MAP__;
  var base = location.hostname.endsWith("github.io") ? "/" + location.pathname.split("/")[1] + "/" : "/";
  var path = decodeURIComponent(location.pathname).replace(/\\u00a0/g," ");
  if (base !== "/" && path.indexOf(base) === 0) path = "/" + path.slice(base.length);
  path = path.replace(/\\/+$/,"").trim() || "/";
  var m = path.match(/^\\/ep(\\d+)$/i);
  var target = m ? "#ep" + m[1] : (MAP[path] || MAP[path.toLowerCase()] || "");
  location.replace(base + (target || ""));
})();
</script></head>
<body style="font-family:sans-serif;padding:40px;text-align:center">
<p>正在前往 Pocapoca 故事村…</p><p><a href="/">回到首頁</a></p>
</body></html>
"""


SITE_URL = "https://www.pocapocastoryvillage.com"
SHARE_PAGE = """<!doctype html>
<html lang="zh-Hant"><head><meta charset="utf-8">
<title>__TITLE__</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="description" content="__DESC__">
<meta property="og:type" content="article">
<meta property="og:site_name" content="Pocapoca 故事村">
<meta property="og:title" content="__TITLE__">
<meta property="og:description" content="__DESC__">
<meta property="og:image" content="__IMG__">
<meta property="og:url" content="__URL__">
<meta name="twitter:card" content="summary_large_image">
<link rel="canonical" href="__URL__">
<meta http-equiv="refresh" content="0;url=__HASH__">
<script>location.replace("__HASH__");</script>
</head><body style="font-family:sans-serif;padding:40px;text-align:center">
<p><a href="__HASH__">__TITLE__</a></p></body></html>
"""


def share_page_html(e, gal):
    h = episode_hash(e)[1:]
    pics = [g for g in gal if g.endswith(".jpg")]
    if pics:
        img = SITE_URL + "/" + pics[0].replace(".jpg", "-m.jpg")
    else:
        img = e["cover"] or SITE_URL + "/img/og.jpg"
    desc = re.sub(r"\s+", " ", e["desc"] or "").strip() or "Pocapoca 故事村的 Podcast"
    if len(desc) > 150:
        desc = desc[:150].rstrip() + "…"
    return (SHARE_PAGE.replace("__TITLE__", html.escape(e["title"] + "｜Poca村長的故事時間"))
            .replace("__DESC__", html.escape(desc))
            .replace("__IMG__", html.escape(img)).replace("__URL__", f"{SITE_URL}/{h}/")
            .replace("__HASH__", f"{SITE_URL}/#{h}"))


def write_page(rel_dir, page):
    os.makedirs(os.path.join(OUT, rel_dir), exist_ok=True)
    with open(os.path.join(OUT, rel_dir, "index.html"), "w", encoding="utf-8") as f:
        f.write(page)


def write_share_page(e, gal):
    """A tiny page per episode (e.g. /ep185/) so a shared link shows that episode's
    title and picture in LINE / Facebook, then opens the episode on the site."""
    write_page(episode_hash(e)[1:], share_page_html(e, gal))


RESERVED = {"img", "data", "fonts", "vid", "podcast插畫", "calendar", "cal", "pod"}


def write_old_link_page(slug, e, gal):
    """Old Wix address (e.g. /j-christmas): a real page with the episode's title and
    description (instead of a 404), pointing search engines to the new /epN/ page."""
    parts = [x for x in slug.strip().strip("/").split("/")]
    if not parts or any(x in ("", ".", "..") or "\\" in x for x in parts):
        return
    if parts[0].lower() in RESERVED or re.fullmatch(r"ep\d+", parts[0], re.I):
        return
    write_page(os.path.join(*parts), share_page_html(e, gal))


def write_sitemap(eps, cal=None):
    urls = [SITE_URL + "/"] + ([SITE_URL + "/calendar/"] if cal and cal.get("open") else [])
    urls += [f"{SITE_URL}/{episode_hash(e)[1:]}/" for e in eps]
    body = "".join(f"<url><loc>{html.escape(u)}</loc></url>\n" for u in dict.fromkeys(urls))
    with open(os.path.join(OUT, "sitemap.xml"), "w", encoding="utf-8") as f:
        f.write('<?xml version="1.0" encoding="UTF-8"?>\n'
                '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n' + body + "</urlset>\n")
    with open(os.path.join(OUT, "robots.txt"), "w", encoding="utf-8") as f:
        f.write(f"User-agent: *\nAllow: /\nSitemap: {SITE_URL}/sitemap.xml\n")


ABOUT_DIR = os.path.join(ROOT, "關於我")
ABOUT_KEYS = {
    "關於故事村": "village", "關於村長": "poca", "出版": "pub", "得獎": "awards", "展覽": "expo",
    "插畫合作": "collab", "跨界合作": "cross", "學歷": "edu", "駐村": "res",
    "About the Village": "village", "About Poca": "poca", "Books": "pub", "Awards": "awards",
    "Exhibitions": "expo", "Illustration": "collab", "Performance": "cross", "Education": "edu", "Residency": "res",
}


def parse_about(path):
    """Read one About text file (see 關於我/about-中文.txt) into a dict."""
    out, key = {}, None
    with open(path, encoding="utf-8-sig") as f:
        for raw in f:
            line = raw.strip()
            if not line or line.startswith("//"):
                continue
            m = re.fullmatch(r"[【\[]\s*(.+?)\s*[】\]]", line)
            if m:
                key = ABOUT_KEYS.get(m.group(1))
                if key is None:
                    print(f"  ! unknown title in {os.path.basename(path)}: {line}")
                continue
            if key in ("village", "poca"):
                out[key] = (out.get(key, "") + line).strip()
            elif key:
                m = re.match(r"^(\d[\d.\-–~／/ ]*?)\s{1,}(\S.*)$", line)
                date, text = (m.group(1).strip(), m.group(2).strip()) if m else ("", line)
                out.setdefault(key, []).append([date.replace("~", "–"), text])
    return out


def write_about():
    files = {"zh": "about-中文.txt", "en": "about-English.txt"}
    data = {}
    for lang, fn in files.items():
        path = os.path.join(ABOUT_DIR, fn)
        if os.path.exists(path):
            data[lang] = parse_about(path)
    if data:
        with open(os.path.join(OUT, "data", "about.json"), "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        print(f"About: {', '.join(data)}")


CAL_DIR = os.path.join(ROOT, "桌曆")
CAL_KEYS = {"開放預購": "open", "標題": "title", "介紹": "intro", "尺寸": "size", "價格": "price",
            "運費": "ship", "免運本數": "freeQty", "截止日": "deadline", "出貨": "shipNote",
            "送出後訊息": "thanks", "匯款銀行": "bank", "匯款帳號": "account", "戶名": "holder",
            "店到店連結": "famiUrl", "店到店說明": "famiNote"}


def write_calendar():
    """Calendar pre-order page: settings from 桌曆/預購設定.txt, photos from 桌曆/照片/."""
    path = os.path.join(CAL_DIR, "預購設定.txt")
    if not os.path.exists(path):
        return None
    cal = {}
    with open(path, encoding="utf-8-sig") as f:
        for raw in f:
            line = raw.strip()
            if not line or line.startswith("//"):
                continue
            m = re.match(r"^([^：:]+)[：:]\s*(.*)$", line)
            if m and m.group(1).strip() in CAL_KEYS:
                cal[CAL_KEYS[m.group(1).strip()]] = m.group(2).strip()
    state = cal.get("open", "是")
    if state in ("隱藏", "不顯示"):   # hide the whole pre-order page until next time
        print("Calendar: hidden")
        return None
    cal["soon"] = state in ("準備中", "即將開放")
    cal["open"] = state in ("是", "開放", "yes", "Yes")
    for k, d in (("price", 340), ("ship", 80), ("freeQty", 4)):
        try:
            cal[k] = int(re.sub(r"[^0-9]", "", str(cal.get(k, d))) or d)
        except ValueError:
            cal[k] = d
    photos = []
    src = os.path.join(CAL_DIR, "照片")
    if os.path.isdir(src):
        from PIL import Image, ImageOps
        dst = os.path.join(OUT, "cal")
        os.makedirs(dst, exist_ok=True)
        files = sorted(f for f in os.listdir(src) if f.lower().endswith(IMG_EXT) and not f.startswith("."))
        for i, f in enumerate(files, 1):
            try:
                im = to_srgb(ImageOps.exif_transpose(Image.open(os.path.join(src, f))))
                im.thumbnail((MAX_SIDE, MAX_SIDE), Image.LANCZOS)
                im.save(os.path.join(dst, f"{i:02d}.jpg"), quality=84, optimize=True, progressive=True)
                photos.append({"src": f"cal/{i:02d}.jpg", "w": im.width, "h": im.height})
            except Exception as exc:
                print(f"  ! skipped 桌曆/照片/{f}: {exc}", file=sys.stderr)
    cal["photos"] = photos
    with open(os.path.join(OUT, "data", "calendar.json"), "w", encoding="utf-8") as f:
        json.dump(cal, f, ensure_ascii=False)
    img = SITE_URL + "/" + photos[0]["src"] if photos else SITE_URL + "/img/og.jpg"
    title = cal.get("title", "插畫桌曆預購")
    desc = cal.get("intro", "")[:150]
    write_page("calendar", SHARE_PAGE.replace("__TITLE__", html.escape(title + "｜Pocapoca 故事村"))
               .replace("__DESC__", html.escape(desc)).replace("__IMG__", html.escape(img))
               .replace("__URL__", f"{SITE_URL}/calendar/").replace("__HASH__", f"{SITE_URL}/#calendar"))
    print(f"Calendar: {'open' if cal['open'] else 'closed'}, {len(photos)} photos")
    return cal


WALL_DIR = os.path.join(ROOT, "桌布")
WALL_PAGE = """<!doctype html><html lang="zh-Hant"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex,nofollow,noarchive,noimageindex">
<title>__TITLE__｜Pocapoca 故事村</title>
<link rel="icon" href="/img/favicon.png">
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Noto+Sans+TC:wght@400;500;700&display=swap">
<style>
:root{--sea:#4f86ab;--panel:#f2f4f3;--paper:#fff;--sky:#f7f0a9;--ribbon:#776d66;--ribbon-fold:#57332d;--ink:#4b463e;--ink-soft:#7b746a;--teal:#3e7a7d;--cream:#f6f1e4;--line:#cfd5d1}
*{box-sizing:border-box}
body{margin:0;font-family:"Noto Sans TC","PingFang TC","Microsoft JhengHei",sans-serif;color:var(--ink);line-height:1.7;
 background-color:var(--sea);background-image:radial-gradient(1200px 600px at 20% 10%,#5e93b6 0,transparent 60%),radial-gradient(900px 500px at 90% 80%,#3d6f93 0,transparent 60%);
 background-attachment:fixed;padding:28px 16px 48px}
.card{max-width:880px;margin:0 auto;background:var(--panel);border-radius:6px;overflow:hidden;box-shadow:0 18px 40px rgba(20,40,60,.25)}
.sky{background:var(--sky);padding:22px 24px 16px;text-align:center;border-bottom:2px dashed rgba(119,109,102,.35)}
.sky small{display:block;color:var(--ink-soft);letter-spacing:.12em;font-size:.8rem}
h1{margin:4px 0 0;font-size:1.6rem;line-height:1.35}
.body{padding:22px clamp(16px,4vw,36px) 30px}
.intro{margin:0 auto 22px;max-width:36em;text-align:center}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:18px;align-items:start}
.item{background:var(--paper);border-radius:12px;padding:12px;box-shadow:0 2px 0 var(--line);display:grid;gap:10px;justify-items:center;text-align:center}
.item img{width:100%;height:auto;border-radius:8px;display:block;background:var(--cream)}
.item.phone img{max-width:180px}
.item b{font-size:1.05rem}
.item small{color:var(--ink-soft);font-size:.82rem;margin-top:-8px}
.go{display:inline-block;text-decoration:none;background:var(--ribbon);color:var(--cream);border-radius:999px;padding:8px 26px;font-weight:700;box-shadow:0 3px 0 var(--ribbon-fold)}
.go:hover{background:#6a615a}
.tips{margin:26px auto 0;max-width:40em;font-size:.9rem;color:var(--ink-soft)}
.tips b{color:var(--ink)}
.foot{text-align:center;margin-top:22px;font-size:.85rem}
.foot a{color:var(--teal)}
</style></head><body>
<main class="card">
<div class="sky"><small>POCAPOCA STORY VILLAGE</small><h1>__TITLE__</h1></div>
<div class="body">
<p class="intro">__INTRO__</p>
<div class="grid">__ITEMS__</div>
<div class="tips">
<p><b>iPhone、iPad：</b>按下「下載」後，長按圖片，選「加入照片」，再到「設定 → 背景圖片」更換。</p>
<p><b>Android：</b>按下「下載」後，到相簿找到圖片，選「設為桌布」。</p>
<p><b>電腦：</b>下載後在圖片上按右鍵，選「設為桌面背景」。</p>
<p>這些桌布是送給桌曆讀者的小禮物，請自己使用就好，不要轉傳或公開分享喔，謝謝你！</p>
</div>
<p class="foot"><a href="/">← 回到 Pocapoca 故事村</a></p>
</div></main></body></html>
"""


def write_wallpapers():
    """Hidden wallpaper page for calendar buyers: images from 桌布/, settings from 桌布/設定.txt.
    Only reachable by its own address (not linked, not in the sitemap, noindex)."""
    path = os.path.join(WALL_DIR, "設定.txt")
    if not os.path.exists(path):
        return
    conf = {}
    with open(path, encoding="utf-8-sig") as f:
        for raw in f:
            line = raw.strip()
            if not line or line.startswith("//"):
                continue
            m = re.match(r"^([^：:]+)[：:]\s*(.*)$", line)
            if m:
                conf[m.group(1).strip()] = m.group(2).strip()
    code = conf.get("網址代碼", "")
    if conf.get("開放", "是") not in ("是", "開放", "yes", "Yes") or not re.fullmatch(r"[A-Za-z0-9_-]{6,}", code):
        print("Wallpapers: off")
        return
    from PIL import Image, ImageOps
    dst = os.path.join(OUT, code)
    os.makedirs(dst, exist_ok=True)
    files = sorted(f for f in os.listdir(WALL_DIR) if f.lower().endswith(IMG_EXT) and not f.startswith("."))
    kinds = {"phone": "手機", "square": "平板・方形", "wide": "電腦"}
    order = {"phone": 0, "square": 1, "wide": 2}
    items = []
    for i, f in enumerate(files, 1):
        try:
            src = os.path.join(WALL_DIR, f)
            im = ImageOps.exif_transpose(Image.open(src))
            w, h = im.size
            kind = "phone" if h / w > 1.3 else ("wide" if w / h > 1.3 else "square")
            ext = os.path.splitext(f)[1].lower()
            name = f"pocapoca-{kind}-{i:02d}{ext}"
            shutil.copy(src, os.path.join(dst, name))          # full size for download
            t = to_srgb(im)
            t.thumbnail((640, 640), Image.LANCZOS)
            t.save(os.path.join(dst, f"preview-{i:02d}.jpg"), quality=80, optimize=True)
            items.append((order[kind], kind, name, f"preview-{i:02d}.jpg", w, h))
        except Exception as exc:
            print(f"  ! skipped 桌布/{f}: {exc}", file=sys.stderr)
    items.sort()
    cards = "".join(
        f'<div class="item {k}"><img src="{p}" alt="{kinds[k]}桌布" loading="lazy" width="{w}" height="{h}">'
        f'<b>{kinds[k]}</b><small>{w} × {h}</small>'
        f'<a class="go" href="{n}" download="{n}">下載</a></div>'
        for _, k, n, p, w, h in items)
    title = conf.get("標題", "桌曆限定桌布")
    page = (WALL_PAGE.replace("__TITLE__", html.escape(title))
            .replace("__INTRO__", html.escape(conf.get("說明", ""))).replace("__ITEMS__", cards))
    write_page(code, page)
    print(f"Wallpapers: {len(items)} images at /{code}/")


def episode_hash(e):
    m = re.match(r"^EP\s*0*(\d+)", e["title"], re.I)
    return "#ep" + m.group(1) if m else "#ep" + e["date"].replace("-", "")


def main():
    overrides = load_json(os.path.join(ROOT, "data", "overrides.json"), {})
    if os.path.isdir(OUT):
        shutil.rmtree(OUT)
    shutil.copytree(SITE_SRC, OUT)
    os.makedirs(os.path.join(OUT, "data"), exist_ok=True)

    write_about()
    cal = write_calendar()
    write_wallpapers()
    eps = parse_rss(fetch_rss(), overrides)
    rows, redirects = [], {}
    for e in eps:
        gal = copy_gallery(e["key"])
        rows.append([e["title"], e["date"], e["dur"], e["slug"], e["story"], e["desc"],
                     e["cover"], e["audio"], e["yt"], gal])
        write_share_page(e, gal)
        if e["slug"] and e["slug"] not in redirects:   # newest episode wins for shared links
            write_old_link_page(e["slug"], e, gal)
            redirects[e["slug"]] = episode_hash(e)
            redirects[e["slug"].lower()] = episode_hash(e)
    extra = load_json(os.path.join(ROOT, "data", "old-links.json"), {})
    for k, v in extra.items():
        redirects.setdefault(k, v)

    with open(os.path.join(OUT, "data", "podcast.json"), "w", encoding="utf-8") as f:
        json.dump({"episodes": rows}, f, ensure_ascii=False, separators=(",", ":"))
    write_sitemap(eps, cal)
    with open(os.path.join(OUT, "404.html"), "w", encoding="utf-8") as f:
        f.write(REDIRECT_PAGE.replace("__MAP__", json.dumps(redirects, ensure_ascii=False)))
    cname = os.path.join(ROOT, "CNAME")
    if os.path.exists(cname):
        shutil.copy(cname, os.path.join(OUT, "CNAME"))
    with open(os.path.join(OUT, ".nojekyll"), "w") as f:
        f.write("")
    with_gal = sum(1 for r in rows if r[9])
    print(f"Built {len(rows)} episodes ({with_gal} with illustrations), {len({e['slug'] for e in eps if e['slug']})} old links.")


if __name__ == "__main__":
    main()
