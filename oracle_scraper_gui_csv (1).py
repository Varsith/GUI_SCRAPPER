"""
Oracle Universal Scraper GUI – v11.0 Production FINAL
======================================================
Toggle OFF = Pure text only
Toggle ON  = Rich format (images, videos, links)

Requirements:
    pip install requests beautifulsoup4 selenium
    ChromeDriver in PATH
"""

import tkinter as tk
from tkinter import filedialog, messagebox, scrolledtext
import threading, re, os, sys, time, json, traceback, base64, csv, unicodedata
from urllib.parse import urljoin, urlparse, urldefrag
from io import BytesIO

try:
    from PIL import Image, ImageTk
    PIL_OK = True
except:
    PIL_OK = False


# ── PyInstaller Runtime Fixes ──
# When frozen by PyInstaller, certifi can't find its CA bundle.
# Fix: set SSL_CERT_FILE to the bundled cert before importing requests.
def _fix_pyinstaller():
    if getattr(sys, 'frozen', False):
        # Running inside PyInstaller bundle
        bundle_dir = sys._MEIPASS if hasattr(sys, '_MEIPASS') else os.path.dirname(sys.executable)

        # Fix 1: SSL certificates for requests
        cert_paths = [
            os.path.join(bundle_dir, "certifi", "cacert.pem"),
            os.path.join(bundle_dir, "certifi", "cert.pem"),
            os.path.join(bundle_dir, "lib", "certifi", "cacert.pem"),
        ]
        for cp in cert_paths:
            if os.path.exists(cp):
                os.environ["SSL_CERT_FILE"] = cp
                os.environ["REQUESTS_CA_BUNDLE"] = cp
                break

        # Fix 2: Selenium manager needs a writable cache directory
        cache_dir = os.path.join(os.path.expanduser("~"), ".oracle_scraper_cache")
        os.makedirs(cache_dir, exist_ok=True)
        os.environ["SE_CACHE_PATH"] = cache_dir

_fix_pyinstaller()

try:
    import requests
    from bs4 import BeautifulSoup, NavigableString, Tag
    BS4_OK = True
except ImportError:
    BS4_OK = False

try:
    from selenium import webdriver
    from selenium.webdriver.chrome.options import Options as ChromeOptions
    from selenium.webdriver.common.by import By
    from selenium.webdriver.support.ui import WebDriverWait
    from selenium.webdriver.support import expected_conditions as EC
    from selenium.common.exceptions import (
        TimeoutException, NoSuchElementException, WebDriverException,
        StaleElementReferenceException
    )
    SELENIUM_OK = True
except ImportError:
    SELENIUM_OK = False

DELAY = 0.4; TIMEOUT = 30; MAX_PAGES = 200
HEADERS = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/124.0.0.0 Safari/537.36"}
SKIP_TEXT = ["JavaScript must be enabled","Copyright ©","About Oracle","Contact Us","Legal Notices","Terms of Use","Document Conventions","Skip to main content","All Pages","Was this page helpful","Tell us how to improve"]
SKIP_FAQ = ["If issue not resolved","Log Ticket","Live Chat","Request Callback","issue not resolved"]
MEDIA_TAGS = frozenset(["img","iframe","video"])

def detect_url_type(url):
    if re.search(r"help-education\.oracle\.com/apex", url, re.I): return "myhelp"
    if re.search(r"docs\.oracle\.com", url, re.I): return "mydocs"
    return "unknown"

def is_skip(t): return any(p in t for p in SKIP_TEXT)
def is_faq_junk(t): return any(p in t for p in SKIP_FAQ)
def clean_url(url): return urldefrag(url)[0]
def abs_url(src, base):
    if not src: return ""
    if src.startswith(("http://","https://")): return src
    return urljoin(base, src)
def normalize_heading(text):
    return f"## {text.lstrip('#').strip()}" if text.lstrip('#').strip() else ""


def clean_unicode_text(text):
    if text is None:
        return ""
    text = unicodedata.normalize("NFKC", str(text))
    replacements = {
        "\u00a0": " ",
        "\u200b": "",
        "\u200c": "",
        "\u200d": "",
        "\ufeff": "",
        "\u2022": "-",
        "\u25cf": "-",
        "\u25cb": "-",
        "\u25a0": "-",
        "\u25aa": "-",
        "\u25ab": "-",
        "\u2023": "-",
        "\u2043": "-",
        "\u2219": "-",
        "\u204c": "-",
        "\u204d": "-",
        "\u2013": "-",
        "\u2014": "-",
        "\u2018": "'",
        "\u2019": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u2192": "->",
        "\u2190": "<-",
        "\u2713": "✓",
        "\u2714": "✓",
        "\u221a": "√",
    }
    for old, new in replacements.items():
        text = text.replace(old, new)
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    return text.strip()


def csv_safe_cell(text):
    return clean_unicode_text(text).replace("\r\n", "\n").replace("\r", "\n")


def md_table_to_html(text):
    """Convert markdown pipe-tables in *text* to HTML <table> markup.

    This is used ONLY for the CSV answer column so the HTML viewer can
    render proper tables.  The .txt output is never touched.
    """
    lines = text.split("\n")
    result = []
    i = 0
    while i < len(lines):
        line = lines[i]
        # Detect start of a markdown table: line starts with |
        if line.strip().startswith("|") and "|" in line.strip()[1:]:
            table_lines = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                table_lines.append(lines[i].strip())
                i += 1
            # Need at least 2 rows (header + separator or header + data)
            if len(table_lines) >= 2:
                html = '<table border="1" cellpadding="6" cellspacing="0">'
                for row_idx, tl in enumerate(table_lines):
                    # Skip separator row (| --- | --- |)
                    cells = [c.strip() for c in tl.strip("|").split("|")]
                    if all(re.match(r'^[-:]+$', c.strip()) for c in cells if c.strip()):
                        continue
                    cell_tag = "th" if row_idx == 0 else "td"
                    html += "<tr>"
                    for cell in cells:
                        html += f"<{cell_tag}>{cell}</{cell_tag}>"
                    html += "</tr>"
                html += "</table>"
                result.append(html)
            else:
                result.extend(table_lines)
        else:
            result.append(line)
            i += 1
    return "\n".join(result)


def markdown_to_csv_rows(markdown_text):
    """Parse markdown into CSV rows.

    Uses look-ahead to distinguish category headings (sidebar topics) from
    question headings:  if ``## X`` is followed (ignoring blanks / separators)
    by another ``## Y`` before any answer text, then X is a category.
    """
    text = csv_safe_cell(markdown_text or "")
    if not text:
        return []

    lines = text.split("\n")

    # ── tokenise ──
    tokens = []
    for idx, raw in enumerate(lines):
        stripped = raw.strip()
        if not stripped:
            tokens.append(("blank", "", idx))
        elif stripped == "---":
            tokens.append(("sep", "", idx))
        elif stripped.startswith("# ") and not stripped.startswith("## "):
            tokens.append(("h1", stripped, idx))
        elif stripped.startswith("## "):
            tokens.append(("h2", clean_unicode_text(stripped[3:]), idx))
        else:
            tokens.append(("text", raw, idx))

    # ── identify category h2s (next substantive token is also h2) ──
    category_indices = set()
    for i, tok in enumerate(tokens):
        if tok[0] != "h2":
            continue
        for j in range(i + 1, len(tokens)):
            nxt = tokens[j][0]
            if nxt in ("blank", "sep", "h1"):
                continue
            if nxt == "h2":
                category_indices.add(i)
            break

    # ── build rows ──
    rows = []
    current_type = ""
    current_question = None
    answer_lines = []

    def flush():
        nonlocal current_question, answer_lines
        if current_question:
            answer = "\n".join(answer_lines).strip()
            if answer:
                # Convert markdown tables to HTML for CSV rendering
                answer = md_table_to_html(answer)
                rows.append({
                    "question": csv_safe_cell(current_question),
                    "answer": csv_safe_cell(answer),
                    "Type": csv_safe_cell(current_type),
                })
        current_question = None
        answer_lines = []

    for i, tok in enumerate(tokens):
        kind = tok[0]
        if kind == "blank":
            if current_question and answer_lines and answer_lines[-1] != "":
                answer_lines.append("")
            continue
        if kind in ("sep", "h1"):
            flush()
            continue
        if kind == "h2":
            if i in category_indices:
                flush()
                current_type = tok[1]
            else:
                flush()
                current_question = tok[1]
            continue
        if current_question:
            answer_lines.append(clean_unicode_text(tok[1]))

    flush()

    # ── fallback for docs-style pages ──
    if not rows:
        current_type = "General"
        current_question = None
        answer_lines = []
        for raw in lines:
            stripped = raw.strip()
            if not stripped or stripped == "---" or stripped.startswith("# "):
                continue
            if stripped.startswith("## "):
                if current_question and answer_lines:
                    ans = md_table_to_html("\n".join(answer_lines).strip())
                    rows.append({
                        "question": csv_safe_cell(current_question),
                        "answer": csv_safe_cell(ans),
                        "Type": csv_safe_cell(current_type),
                    })
                current_question = clean_unicode_text(stripped[3:])
                answer_lines = []
            elif current_question:
                answer_lines.append(clean_unicode_text(raw))
        if current_question and answer_lines:
            ans = md_table_to_html("\n".join(answer_lines).strip())
            rows.append({
                "question": csv_safe_cell(current_question),
                "answer": csv_safe_cell(ans),
                "Type": csv_safe_cell(current_type),
            })

    return [r for r in rows if r["question"] and r["answer"]]

def fmt_img(tag, base, rich):
    if not rich: return ""
    src = tag.get("src","")
    if not src: return ""
    alt = tag.get("alt","").strip() or tag.get("title","").strip() or "image"
    return f"![{alt}]({abs_url(src,base)})"

def fmt_vid(tag, base, rich):
    if not rich: return ""
    src = ""
    if tag.name == "iframe": src = tag.get("src","")
    elif tag.name == "video":
        src = tag.get("src","")
        if not src:
            s = tag.find("source")
            if s: src = s.get("src","")
    if not src: return ""
    title = tag.get("title","").strip() or "video"
    return f"![video: {title}]({abs_url(src,base)})"

def fmt_link(tag, rich):
    href = tag.get("href","")
    if "apex.navigation.dialog" in href or "javascript:" in href: return ""
    t = tag.get_text(strip=True)
    if not t or is_faq_junk(t): return ""
    if rich and href.startswith("http"): return f"[{t}]({href})"
    return t

def code_block(pre):
    cd = pre.select_one(".code-content, .codeblock-content, code")
    t = (cd.get_text().strip() if cd else pre.get_text().strip())
    t = re.sub(r"^Copy\s*","",t).strip()
    return f"```\n{t}\n```" if t else ""

def table_md(table):
    rows = table.find_all("tr")
    if not rows: return ""
    mx = []
    for tr in rows:
        cells = tr.find_all(["th","td"])
        mx.append([(c.get_text(strip=True).replace("\u221a","√").replace("\u2713","✓").replace("\u2714","✓")) or " " for c in cells])
    if not mx: return ""
    nc = max(len(r) for r in mx)
    for r in mx:
        while len(r)<nc: r.append(" ")
    ws = [max(max(len(mx[r][c]) for r in range(len(mx))),3) for c in range(nc)]
    lines = []
    for i,row in enumerate(mx):
        lines.append("| "+" | ".join(row[c].ljust(ws[c]) for c in range(nc))+" |")
        if i==0: lines.append("| "+" | ".join("-"*ws[c] for c in range(nc))+" |")
    return "\n".join(lines)

def list_md_full(el, base, indent=0, rich=True):
    lines = []; is_ol = el.name == "ol"; li_counter = 0
    for ch in el.children:
        if not isinstance(ch, Tag): continue
        if ch.name == "li":
            li_counter += 1
            pad = "  "*indent; bul = f"{li_counter}. " if is_ol else "- "
            parts = []
            for sub in ch.children:
                if isinstance(sub, NavigableString):
                    t = sub.strip()
                    if t: parts.append(t)
                elif isinstance(sub, Tag):
                    if sub.name in MEDIA_TAGS:
                        if rich:
                            m = fmt_img(sub,base,True) if sub.name=="img" else fmt_vid(sub,base,True)
                            if m: parts.append(m)
                        continue
                    if sub.name in ("ul","ol"): continue
                    if sub.name == "a":
                        m = fmt_link(sub, rich)
                        if m: parts.append(m)
                    else:
                        if rich:
                            for im in sub.find_all("img"):
                                m = fmt_img(im,base,True)
                                if m: parts.append(m)
                            for v in sub.find_all(["iframe","video"]):
                                m = fmt_vid(v,base,True)
                                if m: parts.append(m)
                        t = sub.get_text(strip=True)
                        if t: parts.append(t)
            d = " ".join(parts).strip()
            if d: lines.append(f"{pad}{bul}{d}")
            for sub in ch.children:
                if isinstance(sub, Tag) and sub.name in ("ul","ol"):
                    n = list_md_full(sub, base, indent+1, rich)
                    if n: lines.append(n)
        elif ch.name in MEDIA_TAGS:
            if rich:
                m = fmt_img(ch,base,True) if ch.name=="img" else fmt_vid(ch,base,True)
                if m: lines.append(m)
        elif ch.name == "p":
            if rich:
                for im in ch.find_all("img"):
                    m = fmt_img(im,base,True)
                    if m: lines.append(m)
                for v in ch.find_all(["iframe","video"]):
                    m = fmt_vid(v,base,True)
                    if m: lines.append(m)
            t = ch.get_text(strip=True)
            if t and not is_faq_junk(t): lines.append(t)
    return "\n".join(lines)

def safe_filename(t):
    n = re.sub(r"[^\w\s-]","",t or "Oracle_Docs"); n = re.sub(r"\s+","_",n.strip())
    return (n[:80] or "Oracle_Docs")+".txt"

def _any_ancestor_in(el, done):
    """Check if ANY ancestor of el has been processed."""
    for anc in el.parents:
        if id(anc) in done:
            return True
    return False

def extract_blocks(soup, page_url, rich=True):
    body = (soup.find("article") or soup.find("main") or soup.find("div",{"role":"main"}) or soup.find("div",id="dcoc-content-body") or soup.body or soup)
    if not body: return []
    blocks, done = [], set()
    TAGS = ["h1","h2","h3","h4","h5","h6","p","ul","ol","table","pre","blockquote","img","iframe","video"]
    for el in body.find_all(TAGS):
        eid = id(el)
        if eid in done: continue
        done.add(eid)

        # Skip nested lists
        if el.name in ("ul","ol"):
            par = el.find_parent(["ul","ol"])
            if par and id(par) in done: continue

        # Skip media/p/blockquote if ANY ancestor already processed
        if el.name in MEDIA_TAGS:
            if not rich: continue
            if _any_ancestor_in(el, done): continue
        if el.name in ("p","blockquote"):
            if _any_ancestor_in(el, done): continue

        tag, txt = el.name, ""
        if tag.startswith("h") and len(tag)==2:
            r = el.get_text(strip=True)
            if r and not is_skip(r): txt = normalize_heading(r)
        elif tag == "p":
            pts = []
            for ch in el.children:
                if isinstance(ch, NavigableString):
                    t = ch.strip()
                    if t: pts.append(t)
                elif isinstance(ch, Tag):
                    if ch.name in MEDIA_TAGS:
                        if rich:
                            m = fmt_img(ch,page_url,True) if ch.name=="img" else fmt_vid(ch,page_url,True)
                            if m: pts.append(f"\n{m}")
                        continue
                    if ch.name == "a":
                        m = fmt_link(ch, rich)
                        if m: pts.append(m)
                    else:
                        if rich:
                            for im in ch.find_all("img"):
                                m = fmt_img(im,page_url,True)
                                if m: pts.append(f"\n{m}")
                            for v in ch.find_all(["iframe","video"]):
                                m = fmt_vid(v,page_url,True)
                                if m: pts.append(f"\n{m}")
                        t = ch.get_text(strip=True)
                        if t: pts.append(t)
            c = " ".join(pts).strip()
            if c and not is_skip(c): txt = c
        elif tag in ("ul","ol"): txt = list_md_full(el, page_url, rich=rich)
        elif tag == "table": txt = table_md(el)
        elif tag == "pre": txt = code_block(el)
        elif tag == "blockquote":
            r = el.get_text(strip=True)
            if r and not is_skip(r): txt = f"> {r}"
        elif tag == "img" and rich:
            m = fmt_img(el, page_url, True)
            if m: txt = m
        elif tag in ("iframe","video") and rich:
            m = fmt_vid(el, page_url, True)
            if m: txt = m
        if txt and txt.strip() and not is_skip(txt): blocks.append(txt.strip())
    return blocks

# ═══════════════════════════════════════════════
# MYDOCS SCRAPER
# ═══════════════════════════════════════════════
class MyDocsScraper:
    def __init__(self, log, rich=True): self.log = log; self.rich = rich
    def fetch(self, url):
        try:
            r = requests.get(url, headers=HEADERS, timeout=TIMEOUT); r.encoding="utf-8"; r.raise_for_status()
            return BeautifulSoup(r.text, "html.parser")
        except Exception as e: self.log(f"  [WARN] {url.split('/')[-1]}: {e}"); return None
    def scope(self, url):
        p = urlparse(url); path = p.path
        if path.endswith((".htm",".html")): path = path.rsplit("/",1)[0]
        return f"{p.scheme}://{p.netloc}{path}"
    def pn(self, soup, base):
        pv = nx = None
        for a in soup.find_all("a"):
            t = a.get_text(strip=True).lower(); h = a.get("href","")
            if not h or h=="#": continue
            f = clean_url(urljoin(base, h))
            if t in ("previous","previous page"): pv = f
            elif t in ("next","next page"): nx = f
        return pv, nx
    def discover(self, start):
        self.log("[1/3] Discovering pages..."); sc = self.scope(start)
        vis, q, order = {}, [clean_url(start)], []; has_pn = False
        while q and len(vis)<MAX_PAGES:
            url = q.pop(0)
            if url in vis: continue
            time.sleep(DELAY); soup = self.fetch(url)
            if not soup: continue
            vis[url]=soup; order.append(url)
            pv, nx = self.pn(soup, url)
            if pv or nx: has_pn = True
            for lk in (pv, nx):
                if lk and lk not in vis and clean_url(lk).startswith(sc) and lk not in q: q.append(lk)
            for a in soup.find_all("a", href=True):
                h = a["href"]
                if h.startswith(("#","javascript")): continue
                f = clean_url(urljoin(url, h))
                if f.startswith(sc) and f.endswith((".htm",".html")) and f not in vis and f not in q: q.append(f)
        if has_pn: order = self._chain(vis)
        self.log(f"  Found {len(order)} page(s)"); return order, vis
    def _chain(self, vis):
        first = list(vis.keys())[0]
        for u, s in vis.items():
            pv, _ = self.pn(s, u)
            if pv is None or pv not in vis: first = u; break
        o, seen, cur = [], set(), first
        while cur and cur not in seen:
            seen.add(cur); o.append(cur); s = vis.get(cur)
            if not s: break
            _, nx = self.pn(s, cur); cur = nx
        for u in vis:
            if u not in o: o.append(u)
        return o
    def _extract_pages(self, urls, cache):
        pages, dtitle = [], None
        for i, url in enumerate(urls, 1):
            short = url.split('/')[-1] or url
            self.log(f"\n  ({i}/{len(urls)}) {short}")
            soup = cache.get(url) or self.fetch(url)
            if not soup:
                self.log(f"    ⚠ Could not fetch")
                continue
            if not dtitle:
                t = soup.find("title")
                if t: dtitle = t.get_text(strip=True)
            title = ""
            for h in ("h1","h2"):
                tg = soup.find(h)
                if tg: title = tg.get_text(strip=True); break
            blks = extract_blocks(soup, url, self.rich)
            if blks:
                pages.append({"title": title or "Untitled", "blocks": blks})
                ic = sum(1 for b in blks if b.startswith("![") and not b.startswith("![video:"))
                lc = sum(1 for b in blks if re.search(r'(?<!!)\[.+?\]\(https?://', b))
                self.log(f"    ✓ {len(blks)} block(s), {ic} image(s), {lc} link(s)")
            else:
                self.log(f"    ⚠ No content blocks")
        return pages, dtitle
    def _fmt(self, pages, dtitle):
        lines = [f"# {dtitle or 'Oracle Documentation'}", "---\n"]
        for pg in pages:
            lines.append(f"## {pg['title']}")
            for b in pg["blocks"]:
                if b.lstrip("#").strip()==pg["title"]: continue
                lines.append(b); lines.append("")
            lines.append("---\n")
        return "\n".join(lines)
    def scrape_single(self, url):
        self.log("[1/2] Fetching single page...")
        soup = self.fetch(url)
        if not soup: return None, "Could not fetch page."
        self.log("  ✓ Page fetched successfully")
        self.log("\n[2/2] Extracting & formatting...")
        pages, dtitle = self._extract_pages([url], {url: soup})
        if not pages: return None, "No content."
        result = self._fmt(pages, dtitle)
        total_blocks = sum(len(p["blocks"]) for p in pages)
        self.log(f"\n  ✓ Extracted {total_blocks} content block(s) from 1 page")
        return result, None

    def scrape_full(self, start):
        urls, cache = self.discover(start)
        if not urls: return None, "No pages found."
        self.log(f"\n[2/3] Extracting from {len(urls)} page(s)...")
        pages, dtitle = self._extract_pages(urls, cache)
        if not pages: return None, "No content."
        self.log(f"\n[3/3] Formatting {len(pages)} page(s)...")
        result = self._fmt(pages, dtitle)
        total_blocks = sum(len(p["blocks"]) for p in pages)
        self.log(f"  ✓ Total: {total_blocks} content block(s) from {len(pages)} page(s)")
        return result, None

# ═══════════════════════════════════════════════
# MYHELP SCRAPER
# ═══════════════════════════════════════════════
class MyHelpScraper:
    SIDEBAR_SELS = ["#filter-list li.a-ListView-item","#filter-list .a-ListView-item",".a-ListView li.a-ListView-item","[data-role='listview'] li",".js-apex-region li.ui-body-inherit"]
    PAGE_LOADED = "#filter-list, .a-ListView, .t-Report-report, [data-role='listview'], #FAQ_LIST"
    FAQ_REPORT = ["table.t-Report-report","table[aria-label='QNAs']","#FAQ_LIST table","#FAQ_LIST",".t-Report-wrap table"]
    FAQ_Q = "a.showSingle p, a[onclick*='track_faq'] p, a.showSingle, a[onclick*='track_faq']"
    FAQ_LOADED = "#FAQ_LIST .showSingle, #FAQ_LIST a[onclick*='track_faq'], .t-Report-report .showSingle"

    def __init__(self, log, rich=True):
        self.log = log; self.rich = rich; self.driver = None; self._ssel = None

    def _start(self):
        opts = ChromeOptions()
        opts.add_argument("--start-maximized")
        opts.add_argument("--disable-blink-features=AutomationControlled")
        opts.add_experimental_option("excludeSwitches", ["enable-automation"])
        try:
            self.driver = webdriver.Chrome(options=opts)
            return True
        except WebDriverException:
            pass
        try:
            from selenium.webdriver.chrome.service import Service
            import shutil
            cd_path = shutil.which("chromedriver")
            if cd_path:
                self.driver = webdriver.Chrome(service=Service(cd_path), options=opts)
                return True
        except Exception:
            pass
        try:
            for path in ["/usr/local/bin/chromedriver", "/opt/homebrew/bin/chromedriver",
                         os.path.expanduser("~/chromedriver"), os.path.expanduser("~/.local/bin/chromedriver")]:
                if os.path.exists(path):
                    from selenium.webdriver.chrome.service import Service
                    self.driver = webdriver.Chrome(service=Service(path), options=opts)
                    return True
        except Exception:
            pass
        self.log("  [ERROR] Chrome/ChromeDriver not found.")
        self.log("  Install Chrome browser from: https://www.google.com/chrome/")
        self.log("  ChromeDriver should auto-download. If not:")
        self.log("    Mac: brew install chromedriver")
        self.log("    Then: xattr -d com.apple.quarantine $(which chromedriver)")
        return False

    def _quit(self):
        if self.driver:
            try: self.driver.quit()
            except: pass
            self.driver = None

    def _login(self, url):
        self.log("[1/4] Starting browser...")
        if not self._start(): return False
        self.log("\n  ╔═══════════════════════════════════════════╗")
        self.log("  ║  Log in via the browser window.           ║")
        self.log("  ║  5 minute timeout. Don't close browser.   ║")
        self.log("  ╚═══════════════════════════════════════════╝\n")
        self.driver.get(url)
        try:
            WebDriverWait(self.driver, 300).until(EC.presence_of_element_located((By.CSS_SELECTOR, self.PAGE_LOADED)))
            self.log("  ✓ Login detected!"); time.sleep(5); return True
        except TimeoutException: self.log("  [ERROR] Login timed out."); return False

    def _find_sidebar(self):
        for sel in self.SIDEBAR_SELS:
            items = self.driver.find_elements(By.CSS_SELECTOR, sel)
            vis = [e for e in items if e.is_displayed() and e.text.strip()]
            if len(vis) >= 2: self._ssel = sel; return vis
        return []

    def _get_sidebar_fresh(self):
        """Always re-query the DOM to avoid stale element references."""
        if self._ssel:
            try:
                items = self.driver.find_elements(By.CSS_SELECTOR, self._ssel)
                vis = [e for e in items if e.is_displayed() and e.text.strip()]
                if vis:
                    return vis
            except StaleElementReferenceException:
                pass
        return self._find_sidebar()

    def _get_current_q_texts_js(self):
        """Get the set of question texts currently in the FAQ table via JS."""
        try:
            return self.driver.execute_script("""
                var qs = [];
                var sels = ['a.showSingle p', 'a[onclick*="track_faq"] p',
                            'a.showSingle', 'a[onclick*="track_faq"]'];
                for (var s = 0; s < sels.length; s++) {
                    var els = document.querySelectorAll(sels[s]);
                    if (els.length > 0) {
                        els.forEach(function(e) {
                            var t = e.textContent.trim();
                            if (t) qs.push(t);
                        });
                        break;
                    }
                }
                return qs;
            """) or []
        except Exception:
            return []

    def _sel(self, d, name):
        try:
            for e in d.find_elements(By.CSS_SELECTOR, self._ssel or ""):
                c = e.get_attribute("class") or ""
                if "selected" in c and name.lower() in e.text.strip().lower(): return True
        except: pass
        return False

    def _click_wait(self, idx, name):
        """Click sidebar item and wait for FAQ content to fully load/change."""
        # ── snapshot current questions before click ──
        old_qs = set(self._get_current_q_texts_js())

        # ── re-fetch sidebar elements (avoid stale refs) ──
        sb = self._get_sidebar_fresh()
        if idx >= len(sb):
            self.log(f"    [WARN] Sidebar index {idx} out of range ({len(sb)} items)")
            return False

        # ── Stage 1: click ──
        self.log(f"    Stage 1: Clicking sidebar...")
        try:
            self.driver.execute_script("arguments[0].scrollIntoView({block:'center'});", sb[idx])
            time.sleep(0.3)
            self.driver.execute_script("arguments[0].click();", sb[idx])
        except StaleElementReferenceException:
            self.log(f"    [WARN] Stale element, retrying...")
            sb = self._get_sidebar_fresh()
            if idx >= len(sb):
                return False
            self.driver.execute_script("arguments[0].click();", sb[idx])

        # ── Stage 2: wait for selection highlight ──
        self.log(f"    Stage 2: Waiting for selection...")
        try:
            WebDriverWait(self.driver, 15).until(lambda d: self._sel(d, name))
        except TimeoutException:
            pass
        time.sleep(1)

        # ── Stage 3: wait for AJAX spinner to disappear ──
        self.log(f"    Stage 3: Waiting for AJAX...")
        try:
            time.sleep(0.5)
            WebDriverWait(self.driver, 15).until(
                lambda d: len(d.find_elements(By.CSS_SELECTOR,
                    ".u-Processing, .apex-processing, .ct-loading, .t-Report--loading")) == 0
            )
        except TimeoutException:
            pass
        time.sleep(1)

        # ── Stage 4: wait for FAQ rows to appear ──
        self.log(f"    Stage 4: Waiting for FAQ rows...")
        try:
            WebDriverWait(self.driver, 15).until(
                lambda d: len(d.find_elements(By.CSS_SELECTOR, self.FAQ_LOADED)) > 0
            )
        except TimeoutException:
            pass

        # ── Stage 5: verify content actually changed ──
        self.log(f"    Stage 5: Verifying content loaded...")
        try:
            def _content_ready(d):
                new_qs = set(self._get_current_q_texts_js())
                # Content is ready if: questions changed, OR this is the first
                # category (old_qs was empty), OR we at least have questions
                if not old_qs:
                    return len(new_qs) > 0
                return new_qs != old_qs
            WebDriverWait(self.driver, 10).until(_content_ready)
        except TimeoutException:
            # Could be that the category has the same questions — proceed anyway
            self.log(f"    [INFO] Content may match previous (same questions in category)")

        time.sleep(3)
        return True

    def _expand(self):
        try:
            self.driver.execute_script("""(function(){
                document.querySelectorAll('.targetDiv').forEach(function(d){d.style.display='block';});
                document.querySelectorAll('div[id]').forEach(function(d){if(/^div\\d+$/.test(d.id))d.style.display='block';});
                document.querySelectorAll('.showSingle,[onclick*="track_faq"]').forEach(function(e){try{e.click();}catch(x){}});
            })();""")
            time.sleep(2)
            self.driver.execute_script("""
                document.querySelectorAll('.targetDiv').forEach(function(d){d.style.display='block';});
                document.querySelectorAll('div[id]').forEach(function(d){if(/^div\\d+$/.test(d.id))d.style.display='block';});""")
            time.sleep(1)
        except Exception as e: self.log(f"    [WARN] Expand: {e}")

    def _fix(self, src):
        if not src: return ""
        if src.startswith(("http://","https://")): return src
        return urljoin(self.driver.current_url, src)

    def _extract(self):
        """Extract all FAQs currently visible in the report table."""
        rich = self.rich
        html = self.driver.execute_script("return document.documentElement.outerHTML;")
        soup = BeautifulSoup(html, "html.parser")
        faqs = []; report = None
        for sel in self.FAQ_REPORT:
            report = soup.select_one(sel)
            if report: break
        if not report: return faqs
        for row in report.find_all("tr"):
            q_el = row.select_one(self.FAQ_Q)
            if not q_el: continue
            q = q_el.get_text(strip=True)
            if not q: continue
            ans = row.select_one(".targetDiv")
            if not ans:
                divs = row.find_all("div", id=re.compile(r"^div\d+$"))
                if divs: ans = divs[0]
            if not ans: continue
            blocks = [f"## {q}"]
            for junk in ans.select("[class*='feedback'], a.t-Button, .t-Button, a[href*='apex.navigation.dialog']"):
                junk.decompose()
            for div in ans.find_all("div"):
                ch = [c for c in div.children if isinstance(c, Tag)]
                if ch and all(c.name=="a" and ("t-Button" in " ".join(c.get("class",[])) or "apex.navigation.dialog" in c.get("href","")) for c in ch):
                    div.decompose()
            self._walk(ans, blocks, rich)
            clean = [b for b in blocks if b.strip() and not is_faq_junk(b) and not is_skip(b)]
            if clean: faqs.append(clean)
        return faqs

    def _walk(self, container, blocks, rich):
        for ch in container.children:
            if isinstance(ch, NavigableString):
                t = ch.strip()
                if t and len(t)>1 and not is_faq_junk(t): blocks.append(t)
                continue
            if not isinstance(ch, Tag): continue
            tag = ch.name; cls = " ".join(ch.get("class",[]))
            if tag in ("script","style","br","hr"): continue
            if "feedback" in cls or "t-Button" in cls: continue
            if tag in MEDIA_TAGS:
                if rich:
                    if tag == "img":
                        src = self._fix(ch.get("src",""))
                        if src:
                            alt = ch.get("alt","").strip() or ch.get("title","").strip() or "image"
                            blocks.append(f"![{alt}]({src})")
                    else:
                        src = ch.get("src","")
                        if tag=="video" and not src:
                            s = ch.find("source")
                            if s: src = s.get("src","")
                        if src:
                            title = ch.get("title","").strip() or "video"
                            blocks.append(f"![video: {title}]({self._fix(src)})")
                continue
            if tag == "a":
                href = ch.get("href","")
                if "apex.navigation.dialog" in href or "javascript:" in href: continue
                t = ch.get_text(strip=True)
                if t and not is_faq_junk(t):
                    if rich and href.startswith("http"): blocks.append(f"[{t}]({href})")
                    else: blocks.append(t)
                continue
            if tag in ("h1","h2","h3","h4","h5","h6"):
                t = ch.get_text(strip=True)
                if t and not is_faq_junk(t): blocks.append(normalize_heading(t))
                continue
            if tag == "p":
                parts = []
                for sub in ch.children:
                    if isinstance(sub, NavigableString):
                        t = sub.strip()
                        if t: parts.append(t)
                    elif isinstance(sub, Tag):
                        if sub.name in MEDIA_TAGS:
                            if rich:
                                if sub.name == "img":
                                    src = self._fix(sub.get("src",""))
                                    if src:
                                        alt = sub.get("alt","").strip() or "image"
                                        parts.append(f"![{alt}]({src})")
                                else:
                                    src = sub.get("src","")
                                    if src: parts.append(f"![video: video]({self._fix(src)})")
                            continue
                        if sub.name == "a":
                            href = sub.get("href","")
                            if "apex.navigation.dialog" in href: continue
                            t = sub.get_text(strip=True)
                            if t and not is_faq_junk(t):
                                if rich and href.startswith("http"): parts.append(f"[{t}]({href})")
                                else: parts.append(t)
                        else:
                            if rich:
                                for im in sub.find_all("img"):
                                    src = self._fix(im.get("src",""))
                                    if src:
                                        alt = im.get("alt","").strip() or "image"
                                        parts.append(f"![{alt}]({src})")
                                for v in sub.find_all(["iframe","video"]):
                                    vs = v.get("src","")
                                    if vs: parts.append(f"![video: video]({self._fix(vs)})")
                            t = sub.get_text(strip=True)
                            if t: parts.append(t)
                combined = " ".join(parts).strip()
                if combined and not is_faq_junk(combined): blocks.append(combined)
                continue
            if tag in ("ul","ol"):
                m = list_md_full(ch, self.driver.current_url, rich=rich)
                if m: blocks.append(m)
                continue
            if tag == "table":
                m = table_md(ch)
                if m: blocks.append(m)
                continue
            if tag == "pre":
                m = code_block(ch)
                if m: blocks.append(m)
                continue
            if tag == "div":
                if "feedback" in (ch.get("id","")+cls): continue
                if rich:
                    for im in ch.find_all("img", recursive=False):
                        src = self._fix(im.get("src",""))
                        if src:
                            alt = im.get("alt","").strip() or "image"
                            blocks.append(f"![{alt}]({src})")
                    for v in ch.find_all(["iframe","video"], recursive=False):
                        vs = v.get("src","")
                        if vs: blocks.append(f"![video: video]({self._fix(vs)})")
                self._walk(ch, blocks, rich); continue
            if tag in ("span","b","strong","em","i","u","font"):
                t = ch.get_text(strip=True)
                if t and len(t)>1 and not is_faq_junk(t): blocks.append(t)
                continue
            t = ch.get_text(strip=True)
            if t and len(t)>2 and not is_faq_junk(t): blocks.append(t)

    def scrape(self, url):
        if not SELENIUM_OK: return None, "pip install selenium"
        try:
            if not self._login(url): self._quit(); return None, "Login failed."
            self.log(f"\n  Format: {'Rich' if self.rich else 'Text only'}")
            self.log("\n[2/4] Discovering sidebar...")
            time.sleep(2)
            sb = self._find_sidebar()
            if not sb: self._quit(); return None, "Sidebar not found."
            names = [e.text.strip() for e in sb if e.text.strip()]
            self.log(f"  Found {len(names)} categories:")
            for n in names: self.log(f"    - {n}")

            secs, total = [], 0
            for i, name in enumerate(names):
                self.log(f"\n[3/4] ({i+1}/{len(names)}) {name}")

                if not self._click_wait(i, name):
                    self.log("  [WARN] Click failed, retrying...")
                    time.sleep(2)
                    if not self._click_wait(i, name):
                        self.log("  [WARN] Retry also failed, skipping.")
                        continue

                self._expand()
                faqs = self._extract()

                if faqs:
                    secs.append({"title": name, "faqs": faqs})
                    total += len(faqs)
                    self.log(f"  ✓ {len(faqs)} FAQ(s)")
                else:
                    self.log("  ⚠ No FAQs found")

            self._quit()
            if not secs: return None, "No content."
            self.log(f"\n[4/4] Formatting {total} FAQs from {len(secs)} categories...")
            lines = ["# Oracle MyHelp - FAQ Content", f"Source: {url}", "---\n"]
            for s in secs:
                lines.append(f"\n## {s['title']}\n")
                for faq in s["faqs"]:
                    for b in faq: lines.append(b); lines.append("")
                    lines.append("---\n")
            return "\n".join(lines), None
        except Exception as e:
            self._quit(); return None, f"Error: {e}\n{traceback.format_exc()}"

# ═══════════════════════════════════════════════
# GUI — macOS compatible (tk.Button ignores colors on Mac)
# Uses tk.Label-based buttons that support bg/fg/hover on all OS
# ═══════════════════════════════════════════════
O_RED="#C74634"; O_DARK="#312D2A"; O_BG="#F7F6F4"; O_CARD="#FFFFFF"
O_BORDER="#E0DDD9"; O_GREEN="#3A7D34"; O_TEXT="#312D2A"; O_MUTED="#706D69"


class MacButton(tk.Frame):
    """Custom button using tk.Label — works on macOS where tk.Button ignores bg/fg."""
    def __init__(self, parent, text="", command=None,
                 bg="#312D2A", fg="white", hover_bg="#4A4543",
                 disabled_bg="#A09D99", disabled_fg="#D0D0D0",
                 font=("Helvetica", 11, "bold"),
                 padx=18, pady=7, radius=6, **kw):
        super().__init__(parent, bg=parent["bg"] if hasattr(parent, "__getitem__") else O_CARD)
        self._command = command
        self._bg = bg
        self._fg = fg
        self._hover_bg = hover_bg
        self._disabled_bg = disabled_bg
        self._disabled_fg = disabled_fg
        self._enabled = True
        self._text = text

        self.label = tk.Label(
            self, text=text, font=font,
            bg=bg, fg=fg, padx=padx, pady=pady,
            cursor="hand2")
        self.label.pack()

        self.label.bind("<Enter>", self._on_enter)
        self.label.bind("<Leave>", self._on_leave)
        self.label.bind("<Button-1>", self._on_click)

    def _on_enter(self, e):
        if self._enabled:
            self.label.config(bg=self._hover_bg)

    def _on_leave(self, e):
        if self._enabled:
            self.label.config(bg=self._bg)
        else:
            self.label.config(bg=self._disabled_bg)

    def _on_click(self, e):
        if self._enabled and self._command:
            self._command()

    def config(self, **kw):
        if "state" in kw:
            if kw["state"] == "disabled":
                self._enabled = False
                self.label.config(bg=self._disabled_bg, fg=self._disabled_fg, cursor="")
            else:
                self._enabled = True
                self.label.config(bg=self._bg, fg=self._fg, cursor="hand2")
        if "text" in kw:
            self._text = kw["text"]
            self.label.config(text=kw["text"])
        if "bg" in kw:
            self._bg = kw["bg"]
            if self._enabled:
                self.label.config(bg=kw["bg"])

    configure = config


class Toggle(tk.Canvas):
    """Custom toggle switch."""
    def __init__(self, parent, cmd=None, on=True, **kw):
        kw.setdefault("bg", O_CARD)
        super().__init__(parent, width=46, height=26, highlightthickness=0, cursor="hand2", **kw)
        self.on = on
        self.cmd = cmd
        self._draw()
        self.bind("<Button-1>", self._click)

    def _draw(self):
        self.delete("all")
        bg = O_GREEN if self.on else "#B0ADA9"
        cx = 33 if self.on else 13
        # Track
        self.create_oval(0, 3, 26, 23, fill=bg, outline=bg)
        self.create_oval(20, 3, 46, 23, fill=bg, outline=bg)
        self.create_rectangle(13, 3, 33, 23, fill=bg, outline=bg)
        # Knob
        self.create_oval(cx-10, 3, cx+10, 23, fill="white", outline="")

    def _click(self, e=None):
        self.on = not self.on
        self._draw()
        if self.cmd:
            self.cmd(self.on)


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Oracle web Scraper")
        self.geometry("820x700")
        self.minsize(700, 580)
        self.configure(bg=O_BG)
        self.output = None
        self._raw_scrape_result = None
        self.rich = True
        self._ui()

    def _ui(self):
        # ── Red accent ──
        tk.Frame(self, bg=O_RED, height=4).pack(fill="x")

                # ── Header ──
        hd = tk.Frame(self, bg=O_DARK, height=52)
        hd.pack(fill="x")
        hd.pack_propagate(False)

        hd_in = tk.Frame(hd, bg=O_DARK)
        hd_in.pack(side="left", padx=20, pady=8)

        # Embedded PNG logo (SAFE)
        LOGO_B64 = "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"

        self._logo_img = None
        try:
            if PIL_OK:
                img_bytes = base64.b64decode(LOGO_B64)
                img = Image.open(BytesIO(img_bytes))

                # Optional resize (recommended)
                img = img.resize((120, 16))  # adjust if needed

                self._logo_img = ImageTk.PhotoImage(img)
                tk.Label(hd_in, image=self._logo_img, bg=O_DARK).pack(side="left")
        except Exception:
            self._logo_img = None


        # ── Card ──
        card = tk.Frame(self, bg=O_CARD, highlightbackground=O_BORDER,
                        highlightthickness=1)
        card.pack(fill="both", expand=True, padx=20, pady=(14, 18))

        # ── Target URL section ──
        sec = tk.Frame(card, bg=O_CARD)
        sec.pack(fill="x", padx=24, pady=(20, 0))

        tk.Label(sec, text="Target URL", font=("Helvetica", 13, "bold"),
                 fg=O_TEXT, bg=O_CARD).pack(anchor="w")
        tk.Label(sec, text="Paste an Oracle Docs or MyHelp URL to begin",
                 font=("Helvetica", 10), fg=O_MUTED, bg=O_CARD
                 ).pack(anchor="w", pady=(2, 10))

        # URL entry with border
        entry_wrap = tk.Frame(sec, bg=O_DARK, bd=0)
        entry_wrap.pack(fill="x")
        self.uv = tk.StringVar()
        self.uv.trace_add("write", self._on_url)
        self.url_entry = tk.Entry(
            entry_wrap, textvariable=self.uv,
            font=("Helvetica", 12), relief="flat",
            bg=O_CARD, fg=O_TEXT, insertbackground=O_TEXT)
        self.url_entry.pack(fill="x", padx=2, pady=2, ipady=8)

        # ── Controls row ──
        ctrl = tk.Frame(sec, bg=O_CARD)
        ctrl.pack(fill="x", pady=(12, 0))

        # Toggle (left)
        tgl_box = tk.Frame(ctrl, bg=O_CARD)
        tgl_box.pack(side="left")
        self.tgl = Toggle(tgl_box, cmd=self._on_toggle, on=True, bg=O_CARD)
        self.tgl.pack(side="left")
        self.tgl_lbl = tk.Label(tgl_box, text="  Include Images",
                                font=("Helvetica", 11), fg=O_TEXT, bg=O_CARD)
        self.tgl_lbl.pack(side="left")

        # Start Scraping button (right)
        self.btn = MacButton(
            ctrl, text="  Start Scraping  ", command=self._go,
            bg=O_DARK, fg="white", hover_bg="#4A4543",
            font=("Helvetica", 12, "bold"), padx=22, pady=8)
        self.btn.pack(side="right")

        # ── Status row ──
        st = tk.Frame(sec, bg=O_CARD)
        st.pack(fill="x", pady=(10, 0))
        self.tlbl = tk.Label(st, text="Waiting for URL...",
                             font=("Helvetica", 10), fg=O_MUTED,
                             bg=O_CARD, anchor="w")
        self.tlbl.pack(side="left")
        self.mlbl = tk.Label(st, text="Images: ON",
                             font=("Helvetica", 10, "bold"),
                             fg=O_GREEN, bg=O_CARD)
        self.mlbl.pack(side="right")

        # ── Separator ──
        tk.Frame(card, bg=O_BORDER, height=1).pack(fill="x", padx=24, pady=(14, 0))

        # ── Output Log section ──
        log_sec = tk.Frame(card, bg=O_CARD)
        log_sec.pack(fill="both", expand=True, padx=24, pady=(10, 0))
        tk.Label(log_sec, text="Output Log", font=("Helvetica", 11, "bold"),
                 fg=O_TEXT, bg=O_CARD).pack(anchor="w", pady=(0, 6))

        log_wrap = tk.Frame(log_sec, bg=O_DARK)
        log_wrap.pack(fill="both", expand=True)
        self.log_w = scrolledtext.ScrolledText(
            log_wrap, height=14,
            font=("SF Mono", 10) if sys.platform == "darwin" else ("Consolas", 10),
            bg="#1C1B1F", fg="#E6E1DC", insertbackground="white",
            relief="flat", wrap="word", state="disabled",
            selectbackground=O_RED, selectforeground="white")
        self.log_w.pack(fill="both", expand=True, padx=1, pady=1)

        # ── Bottom action bar ──
        bar = tk.Frame(card, bg=O_CARD)
        bar.pack(fill="x", padx=24, pady=(12, 18))

        self.save_btn = MacButton(
            bar, text="  💾  Save as .txt  ", command=self._save,
            bg=O_DARK, fg="white", hover_bg="#4A4543",
            disabled_bg="#C8C5C1", disabled_fg="#888",
            font=("Helvetica", 11, "bold"), padx=16, pady=6
        )
        self.save_btn.config(state="disabled")

        self.save_csv_btn = MacButton(
            bar, text="  ⬇  Save as .csv  ", command=self._save_csv,
            bg=O_DARK, fg="white", hover_bg="#4A4543",
            disabled_bg="#C8C5C1", disabled_fg="#888",
            font=("Helvetica", 11, "bold"), padx=16, pady=6
        )
        self.save_csv_btn.config(state="disabled")

        clear = MacButton(
            bar, text="  Clear Log  ", command=self._cl,
            bg=O_BORDER, fg=O_TEXT, hover_bg="#C8C5C1",
            font=("Helvetica", 10), padx=14, pady=5)
        clear.pack(side="right")

    def _on_toggle(self, on):
        self.rich = on
        self.mlbl.config(text="Images: ON" if on else "Images: OFF", fg=O_GREEN if on else O_MUTED)
        self.tgl_lbl.config(text="Include Images " if on else "Include Images ")

    def _on_url(self, *a):
        u = self.uv.get().strip()
        if not u: self.tlbl.config(text="Waiting for URL...", fg=O_MUTED); return
        t = detect_url_type(u)
        if t=="myhelp": self.tlbl.config(text="🔒  MyHelp — SSO login required", fg=O_RED)
        elif t=="mydocs": self.tlbl.config(text="🌐  Oracle Docs — public access", fg=O_GREEN)
        else: self.tlbl.config(text="⚠  Unrecognized URL format", fg="#B5651D")

    def _log(self, m):
        message = clean_unicode_text(m)
        def do():
            self.log_w.config(state="normal")
            self.log_w.insert("end", message+"\n")
            self.log_w.see("end")
            self.log_w.config(state="disabled")
        self.after(0, do)

    def _cl(self):
        self.log_w.config(state="normal")
        self.log_w.delete("1.0", "end")
        self.log_w.config(state="disabled")
        self.output = None
        self._raw_scrape_result = None
        self.save_btn.config(state="disabled")
        if self.save_btn.winfo_ismapped():
            self.save_btn.pack_forget()
        if self.save_csv_btn.winfo_ismapped():
            self.save_csv_btn.pack_forget()

    def _go(self):
        u = self.uv.get().strip()
        if not u: messagebox.showwarning("No URL","Paste a URL first."); return
        if not BS4_OK: messagebox.showerror("Missing","pip install requests beautifulsoup4"); return
        t = detect_url_type(u)
        if t=="unknown": messagebox.showwarning("Unknown","Supported:\n• help-education.oracle.com/apex/...\n• docs.oracle.com/..."); return
        if t=="myhelp" and not SELENIUM_OK: messagebox.showerror("Missing","pip install selenium + ChromeDriver"); return
        mode = "full"
        if t == "mydocs":
            ch = messagebox.askyesnocancel("Scrape Scope","Scrape ALL linked pages?\n\nYes → All sidebar/linked pages\nNo → Only this single page\nCancel → Abort")
            if ch is None: return
            if not ch: mode = "single"
        rich_now = self.rich
        self._cl()
        self.btn.config(state="disabled", text="  Scraping...  ")
        threading.Thread(target=self._run, args=(u, t, mode, rich_now), daemon=True).start()

    def _run(self, url, typ, mode, rich):
        self._log(f"URL:    {url}")
        self._log(f"Type:   {typ.upper()}")
        self._log(f"Mode:   {mode.upper()}")
        self._log(f"Format: {'Rich (images+links)' if rich else 'Text only (no links/images)'}")
        self._log("═" * 55)

        try:
            if typ == "mydocs":
                s = MyDocsScraper(self._log, rich)
                res, err = s.scrape_single(url) if mode == "single" else s.scrape_full(url)
            else:
                res, err = MyHelpScraper(self._log, rich).scrape(url)

            if err:
                self._log(f"\n[ERROR] {err}")
                self.after(0, lambda: messagebox.showerror("Error", err))

            elif res:
                self.output = clean_unicode_text(res)
                # Also store raw HTML tables from scraper for CSV usage
                self._raw_scrape_result = res
                ic = self.output.count("![") - self.output.count("![video:")
                vc = res.count("![video:")
                lc = len(re.findall(r'(?<!!)\[.+?\]\(https?://', res))

                self._log(f"\n{'═' * 55}")
                self._log("  ✓ Complete")
                self._log(f"  Lines:  {self.output.count(chr(10))}")
                self._log(f"  Images: {ic}")
                self._log(f"  Videos: {vc}")
                self._log(f"  Links:  {lc}")
                self._log("  → Click 'Save as .txt' or 'Save as .csv' to download")

                self.after(0, self._show_save_button)

        except Exception as e:
            self._log(f"\n[FATAL] {e}")
            self._log(traceback.format_exc())

        finally:
            # Always reset the button back to "Start Scraping" when done
            self.after(0, self._reset_scrape_button)
    def _save(self):
        if not self.output: return
        fp = filedialog.asksaveasfilename(defaultextension=".txt", filetypes=[("Text","*.txt"),("All","*.*")], initialfile="Oracle_Scraped_Content.txt")
        if fp:
            with open(fp, "w", encoding="utf-8") as f: f.write(self.output)
            self._log(f"\nSaved → {fp}"); messagebox.showinfo("Saved", f"File saved:\n{fp}")

    def _save_csv(self):
        if not self.output:
            return
        rows = markdown_to_csv_rows(self.output)
        if not rows:
            messagebox.showwarning("No FAQ Data", "No structured FAQ rows were found to save as CSV.")
            return
        fp = filedialog.asksaveasfilename(
            defaultextension=".csv",
            filetypes=[("CSV","*.csv"), ("All","*.*")],
            initialfile="Oracle_Scraped_Content.csv"
        )
        if fp:
            with open(fp, "w", encoding="utf-8-sig", newline="") as f:
                writer = csv.DictWriter(f, fieldnames=["question", "answer", "Type"])
                writer.writeheader()
                writer.writerows(rows)
            self._log(f"Saved CSV → {fp}")
            messagebox.showinfo("Saved", f"CSV file saved:{fp}")

    def _show_save_button(self):
        if not self.save_btn.winfo_ismapped():
            self.save_btn.pack(side="left")
        self.save_btn.config(state="normal")
        if not self.save_csv_btn.winfo_ismapped():
            self.save_csv_btn.pack(side="left", padx=(8, 0))
        self.save_csv_btn.config(state="normal")

    def _reset_scrape_button(self):
        """Reset the Start Scraping button back to normal after scraping finishes."""
        self.btn.config(state="normal", text="  Start Scraping  ")
if __name__ == "__main__":
    App().mainloop()