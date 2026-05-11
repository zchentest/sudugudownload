#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
速读谷 (sudugu.org) 小说下载器
==================================
功能：
  1. 展示排行榜（多板块入口：最新更新/阅读排行/完结小说等）
  2. 搜索小说，点击搜索结果下载
  3. 从 TXT 下载页解析分卷链接，逐一下载并按顺序合并为完整 TXT
  4. 下载过程显示进度、百分比、预计剩余时间

依赖安装：
  pip install requests beautifulsoup4

使用方式：
  python sudugu_downloader.py
"""

import os
import re
import sys
import time
import gzip
import requests
from bs4 import BeautifulSoup

import urllib3
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

# ============================================================
# 全局配置
# ============================================================
BASE_URL = "https://www.sudugu.org"
# 下载保存目录
SAVE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "novels_sudugu")

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Encoding": "gzip, deflate",  # 启用 gzip 压缩，大幅减少传输数据量
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    "Connection": "keep-alive",
    "Referer": BASE_URL,
}

TIMEOUT = (12, 40)
# 分卷下载间隔（秒），设为 0 提速，遇到问题可调大
DOWNLOAD_DELAY = 0.2


# ============================================================
# 工具函数
# ============================================================
def safe_get(url: str, retries: int = 3) -> requests.Response:
    """安全发送 GET 请求，支持失败重试。"""
    for attempt in range(1, retries + 1):
        try:
            resp = requests.get(url, headers=HEADERS, timeout=TIMEOUT)
            resp.raise_for_status()
            if not resp.encoding or resp.encoding.lower() in ("iso-8859-1", "windows-1252"):
                resp.encoding = "utf-8"
            return resp
        except requests.RequestException as e:
            print(f"  [重试 {attempt}/{retries}] 请求失败: {e}")
            if attempt < retries:
                time.sleep(2)
    print("  [x] 请求失败，已耗尽重试次数。")
    sys.exit(1)


def extract_book_id(url: str) -> str:
    """从 URL 中提取书籍 ID。"""
    m = re.search(r'/(\d+)/', url)
    return m.group(1) if m else ""


def clean_filename(name: str) -> str:
    """清理文件名中的非法字符。"""
    return re.sub(r'[\\/:*?"<>|\r\n]', '_', name).strip()


def ensure_save_dir():
    """确保下载目录存在。"""
    os.makedirs(SAVE_DIR, exist_ok=True)


def parse_page_info(soup: BeautifulSoup) -> int:
    """
    从分页区域解析总页数。
    分页 HTML: <div class="page"><ul><li><span>3/413</span></li>...</ul></div>
    格式: "N/总页数"
    """
    span = soup.select_one("div.page ul li span")
    if span:
        text = span.get_text(strip=True)
        m = re.search(r'/(\d+)', text)
        if m:
            return int(m.group(1))
    # 兜底：查找所有页码链接
    page_nums = []
    for a in soup.select("div.page a"):
        nm = re.search(r'(\d+)', a.get_text(strip=True))
        if nm:
            page_nums.append(int(nm.group(1)))
    if page_nums:
        return max(page_nums)
    return 1


# ============================================================
# 首页：发现排行榜入口板块
# ============================================================
def discover_ranking_sections() -> list[dict]:
    """
    解析首页，发现排行榜相关的板块入口。

    首页板块示例：
      <h2><a href="/zuixin/">最新更新</a><span><a href="/zuixin/">全部</a></span></h2>
      <h2><a href="/paihang/">阅读排行</a><span><a href="/paihang/">全部</a></span></h2>
      <h2><a href="/wanjie/">完结小说</a><span><a href="/wanjie/">全部</a></span></h2>

    返回:
      [{"name": "最新更新", "url": "/zuixin/", "type": "zuixin"},
       {"name": "阅读排行", "url": "/paihang/", "type": "paihang"},
       {"name": "完结小说", "url": "/wanjie/", "type": "wanjie"}]
    """
    print(f"正在获取首页...")
    resp = safe_get(BASE_URL + "/")
    soup = BeautifulSoup(resp.text, "html.parser")

    sections = []
    seen_urls = set()

    # 查找所有 h2 标题及其"全部"链接
    for h2 in soup.select("div.container > h2"):
        # 标题文字
        title_tag = h2.select_one("a")
        if not title_tag:
            continue
        name = title_tag.get_text(strip=True)

        # 查找"全部"链接
        all_tag = h2.select_one("span a")
        if not all_tag:
            continue
        url = all_tag.get("href", "").strip()
        if not url or url in seen_urls:
            continue

        # 只保留有实际列表的板块（排除非列表类板块如关于我们、留言等）
        # 通过板块名判断
        skip_keywords = ["关于", "留言", "联系", "帮助", "公告", "阅读记录", "换肤", "设置", "网站"]
        if any(k in name for k in skip_keywords):
            continue

        # 判断板块类型
        section_type = "other"
        if "排行" in name or "榜" in name:
            section_type = "paihang"
        elif "更新" in name:
            section_type = "zuixin"
        elif "完结" in name or "完本" in name:
            section_type = "wanjie"
        elif "最新" in name:
            section_type = "zuixin"
        elif "推荐" in name or "热门" in name:
            section_type = "zuixin"

        sections.append({
            "name": name,
            "url": url,
            "type": section_type,
        })
        seen_urls.add(url)

    return sections


# ============================================================
# 解析函数
# ============================================================
def parse_book_card(item) -> dict | None:
    """
    解析一个书籍卡片元素。

    HTML: <div class="item"><a href="/51/"><img .../></a>
            <div class="itemtxt"><h1><a href="/51/">捞尸人</a></h1>...
    """
    try:
        title_tag = item.select_one("div.itemtxt h1 a") or item.select_one("div.itemtxt h3 a")
        if not title_tag:
            return None
        title = title_tag.get_text(strip=True)
        book_url = title_tag.get("href", "").strip()
        if not book_url.endswith("/"):
            book_url += "/"
        book_id = extract_book_id(book_url)
        if not book_id:
            return None

        author = ""
        author_tag = item.select_one("div.itemtxt p a")
        if author_tag:
            author = author_tag.get_text(strip=True)
            author = re.sub(r'^作者[：:]?', '', author)

        spans = item.select("div.itemtxt p span")
        status = spans[0].get_text(strip=True) if len(spans) > 0 else ""
        category = spans[1].get_text(strip=True) if len(spans) > 1 else ""

        info_parts = []
        if status:
            info_parts.append(status)
        if category:
            info_parts.append(category)

        return {
            "title": title,
            "author": author,
            "url": book_url,
            "book_id": book_id,
            "info": " | ".join(info_parts),
        }
    except Exception:
        return None


def parse_book_list(html: str) -> list[dict]:
    """从 HTML 中解析书籍列表。"""
    soup = BeautifulSoup(html, "html.parser")
    books = []
    for item in soup.select("div.item"):
        book = parse_book_card(item)
        if book:
            books.append(book)
    return books


def fetch_book_list_page(url: str) -> tuple[list[dict], int]:
    """
    获取书籍列表页面（排行榜、完结、最新更新等共用）。

    分页 URL 规则（排行榜）：
      第1页: /paihang/
      第2页: /paihang/2.html
      第N页: /paihang/{N}.html

    Returns:
        (书籍列表, 总页数)
    """
    print(f"正在获取列表: {url}")
    resp = safe_get(url)
    soup = BeautifulSoup(resp.text, "html.parser")
    books = parse_book_list(resp.text)
    total_pages = parse_page_info(soup)
    return books, total_pages


def parse_search_results(keyword: str, page: int = 1) -> tuple[list[dict], int]:
    """
    搜索小说。

    URL: /i/sor.aspx?key={keyword}
    """
    if page == 1:
        url = f"{BASE_URL}/i/sor.aspx?key={keyword}"
    else:
        url = f"{BASE_URL}/i/sor.aspx?key={keyword}&page={page}"

    print(f"正在搜索: {keyword} (第{page}页)")
    resp = safe_get(url)
    soup = BeautifulSoup(resp.text, "html.parser")
    books = parse_book_list(resp.text)
    total_pages = parse_page_info(soup)
    return books, total_pages


def parse_book_detail(book_url: str) -> dict:
    """
    解析书籍详情页，提取书名、作者和 TXT 下载页链接。
    """
    full_url = BASE_URL + book_url
    print(f"正在获取书籍详情: {full_url}")
    resp = safe_get(full_url)
    soup = BeautifulSoup(resp.text, "html.parser")

    title = ""
    title_tag = soup.select_one("div.itemtxt h1 a") or soup.select_one("div.itemtxt h3 a")
    if title_tag:
        title = title_tag.get_text(strip=True)

    author = ""
    author_tag = soup.select_one("div.itemtxt p a")
    if author_tag:
        author = author_tag.get_text(strip=True)
        author = re.sub(r'^作者[：:]?', '', author)

    # 提取 TXT 下载页链接
    txt_page_url = ""
    op = soup.select_one("h2.op.bb")
    if op:
        for a in op.find_all("a"):
            text = a.get_text(strip=True)
            if "TXT下载" in text or "txt" in text.lower():
                href = a.get("href", "").split("#")[0]
                if href:
                    txt_page_url = href if href.startswith("/") else "/" + href
                    break

    return {
        "title": title,
        "author": author,
        "url": book_url,
        "txt_page_url": txt_page_url,
    }


def parse_txt_parts(book_id: str, txt_page_url: str) -> list[tuple[str, str]]:
    """
    解析 TXT 下载页，提取所有分卷链接。

    返回: [(分卷名, 分卷URL), ...]，按分卷顺序排列
    """
    if not txt_page_url:
        return []

    full_url = BASE_URL + txt_page_url
    print(f"正在获取 TXT 下载页: {full_url}")
    resp = safe_get(full_url)
    soup = BeautifulSoup(resp.text, "html.parser")

    links = []
    for a in soup.find_all("a", href=True):
        href = a.get("href", "")
        text = a.get_text(strip=True)
        if f"/txt/" in href and f"id={book_id}" in href:
            links.append((text, href))

    # 按分卷编号排序并去重
    def sort_key(item):
        m = re.search(r'[?&]p=(\d+)', item[1])
        return int(m.group(1)) if m else 0

    links.sort(key=sort_key)

    seen = set()
    unique = []
    for text, href in links:
        if href not in seen:
            seen.add(href)
            unique.append((text, href))

    return unique


# ============================================================
# 下载功能（带进度显示）
# ============================================================
def download_novel(book_url: str):
    """
    下载整本小说：详情页 -> TXT下载页 -> 分卷列表 ->
    逐一分卷下载 -> 按顺序合并 -> 保存为完整 TXT。
    """
    # --- Step 1: 书籍详情 ---
    detail = parse_book_detail(book_url)
    title = detail["title"]
    author = detail["author"]
    txt_page_url = detail["txt_page_url"]

    if not title:
        print("  [x] 无法获取书名，跳过。")
        return

    print(f"\n[*] 书名: {title}")
    print(f"[*] 作者: {author}")
    print(f"[*] TXT下载页: {txt_page_url or '未找到'}")

    # --- Step 2: 分卷列表 ---
    book_id = extract_book_id(book_url)
    if not book_id:
        print("  [x] 无法获取书籍 ID。")
        return

    txt_parts = parse_txt_parts(book_id, txt_page_url)

    if not txt_parts:
        print("  [x] 未找到 TXT 分卷链接。")
        return

    print(f"[*] 找到 {len(txt_parts)} 个分卷")

    # --- Step 3: 确认 ---
    confirm = input(f"\n确认下载《{title}》共 {len(txt_parts)} 个分卷？(y/n): ").strip().lower()
    if confirm != "y":
        print("已取消。")
        return

    # --- Step 4: 逐一分卷下载并合并 ---
    print(f"\n开始下载《{title}》...")
    ensure_save_dir()

    total_parts = len(txt_parts)
    all_parts_text: list[str] = []
    start_time = time.time()
    total_bytes = 0  # 累计已下载字节数
    expected_total_bytes = 0  # 所有分卷文件总大小（有 Content-Length 时）

    for i, (part_name, part_url) in enumerate(txt_parts, 1):
        try:
            full_url = BASE_URL + part_url if part_url.startswith("/") else part_url

            resp = requests.get(full_url, headers=HEADERS, timeout=(12, 120),
                                stream=True, verify=False)

            content_length = int(resp.headers.get("Content-Length", 0))
            if content_length > 0:
                expected_total_bytes += content_length

            downloaded_bytes = 0
            chunks = []
            last_print_time = 0

            for chunk in resp.iter_content(chunk_size=256 * 1024):  # 增大 chunk 减少 print 次数
                if chunk:
                    chunks.append(chunk)
                    downloaded_bytes += len(chunk)
                    total_bytes += len(chunk)

                    now = time.time()
                    if now - last_print_time >= 0.8:  # 改为 0.8 秒刷新一次，减少终端刷屏开销
                        last_print_time = now
                        elapsed = time.time() - start_time

                        # 当前分卷进度条
                        if content_length > 0:
                            part_pct = downloaded_bytes * 100 // content_length
                            bar_len = 12
                            filled = bar_len * downloaded_bytes // content_length
                            bar = "=" * filled + "-" * (bar_len - filled)
                            part_info = f"[{bar}]{part_pct}%"
                        else:
                            if downloaded_bytes >= 1024 * 1024:
                                dl_str = f"{downloaded_bytes / (1024*1024):.1f}MB"
                            else:
                                dl_str = f"{downloaded_bytes / 1024:.0f}KB"
                            part_info = dl_str

                        # 累计大小
                        if total_bytes >= 1024 * 1024:
                            total_str = f"{total_bytes / (1024*1024):.1f}MB"
                        else:
                            total_str = f"{total_bytes / 1024:.0f}KB"

                        # 预估剩余时间
                        speed = total_bytes / elapsed if elapsed > 0 else 0
                        if speed > 0 and expected_total_bytes > 0:
                            remaining_bytes = expected_total_bytes - total_bytes
                            eta_sec = remaining_bytes / speed
                            if eta_sec >= 60:
                                eta_str = f"{int(eta_sec // 60)}分{int(eta_sec % 60)}秒"
                            else:
                                eta_str = f"{int(eta_sec)}秒"
                        elif speed > 0 and content_length > 0:
                            remaining_bytes = content_length - downloaded_bytes
                            eta_sec = remaining_bytes / speed
                            if eta_sec >= 60:
                                eta_str = f"{int(eta_sec // 60)}分{int(eta_sec % 60)}秒"
                            else:
                                eta_str = f"{int(eta_sec)}秒"
                        else:
                            eta_str = "..."

                        print(
                            f"\r  {part_info} ({i}/{total_parts}) | {total_str} | 剩余: {eta_str}    ",
                            end="", flush=True
                        )

            raw_data = b"".join(chunks)
            resp.raise_for_status()

            if not resp.encoding or resp.encoding.lower() in ("iso-8859-1", "windows-1252"):
                resp.encoding = "utf-8"
            try:
                raw_text = raw_data.decode(resp.encoding or "utf-8")
            except (UnicodeDecodeError, LookupError):
                raw_text = raw_data.decode("utf-8", errors="replace")

            lines = [l.strip() for l in raw_text.splitlines() if l.strip()]
            part_text = "\n".join(lines)

            if part_text.startswith("<") or "<!DOCTYPE" in part_text[:100]:
                soup2 = BeautifulSoup(raw_text, "html.parser")
                for selector in ["pre", "div.con", "div.content", "#content"]:
                    el = soup2.select_one(selector)
                    if el:
                        paras = el.find_all("p")
                        if paras:
                            part_text = "\n\n".join(p.get_text(strip=True) for p in paras if p.get_text(strip=True))
                            break
                        else:
                            for tag in soup2.find_all(["script", "style", "nav"]):
                                tag.decompose()
                            part_text = el.get_text("\n", strip=True)
                        break
                if part_text.startswith("<"):
                    body = soup2.find("body")
                    if body:
                        for tag in body.find_all(["script", "style"]):
                            tag.decompose()
                        part_text = body.get_text("\n", strip=True)

            if part_text and len(part_text) > 50:
                all_parts_text.append(part_text)
            else:
                print(f"\n  [!] 分卷 {i} 内容为空或过短")

        except Exception as e:
            print(f"\n  [!] 分卷 {i} 下载失败: {part_name} - {e}")

        time.sleep(DOWNLOAD_DELAY)

    elapsed = time.time() - start_time
    if total_bytes >= 1024 * 1024:
        total_str = f"{total_bytes / (1024*1024):.1f}MB"
    else:
        total_str = f"{total_bytes / 1024:.0f}KB"

    if expected_total_bytes > 0:
        expected_str = f"/{expected_total_bytes / (1024*1024):.1f}MB"
    else:
        expected_str = ""

    print(f"\r  下载完成: {total_parts}/{total_parts} 分卷 | {total_str}{expected_str} | {elapsed:.1f}秒    ")

    # --- Step 5: 合并保存 ---
    if not all_parts_text:
        print("  [x] 所有分卷下载均失败。")
        return

    # 生成文件名
    safe_title = clean_filename(title)
    safe_author = clean_filename(author) if author else ""
    if safe_author:
        out_name = f"{safe_title} - {safe_author}.txt"
    else:
        out_name = f"{safe_title}.txt"

    out_path = os.path.join(SAVE_DIR, out_name)
    # 防止重名
    if os.path.exists(out_path):
        counter = 1
        while True:
            new_name = f"{safe_title} - {safe_author}({counter}).txt" if safe_author else f"{safe_title}({counter}).txt"
            new_path = os.path.join(SAVE_DIR, new_name)
            if not os.path.exists(new_path):
                out_path = new_path
                break
            counter += 1

    with open(out_path, "w", encoding="utf-8", errors="replace") as f:
        f.write(f"{'=' * 60}\n")
        f.write(f"书名: {title}\n")
        f.write(f"作者: {author}\n")
        f.write(f"来源: {BASE_URL}{book_url}\n")
        f.write(f"分卷数: {len(all_parts_text)}\n")
        f.write(f"{'=' * 60}\n\n")
        for i, part_text in enumerate(all_parts_text, 1):
            f.write(f"\n{'=' * 40}\n")
            f.write(f"第 {i} 分卷\n")
            f.write(f"{'=' * 40}\n\n")
            f.write(part_text)
            f.write("\n")

    file_size = os.path.getsize(out_path)
    size_mb = file_size / (1024 * 1024)
    total_time = time.time() - start_time

    print(f"\n[OK] 下载完成！")
    print(f"   文件: {out_path}")
    print(f"   大小: {size_mb:.2f} MB")
    print(f"   耗时: {total_time:.1f} 秒")


# ============================================================
# 交互界面
# ============================================================
def show_ranking_menu():
    """
    排行榜入口：
      - 1个板块时：直接进入该板块列表
      - 多个板块时：展示板块选择菜单
    """
    sections = discover_ranking_sections()

    if not sections:
        print("  [x] 未发现排行榜板块。")
        return

    # 只有一个板块，直接进入
    if len(sections) == 1:
        sec = sections[0]
        print(f"\n[*] 发现板块: {sec['name']}")
        section_url = BASE_URL + sec["url"]
        books, total = fetch_book_list_page(section_url)
        if books:
            show_list(books, total, 1, section_url, lambda p: fetch_book_list_page(
                (sec["url"].rstrip("/") + f"/{p}.html") if p > 1 else sec["url"]
            ), sec["name"])
        return

    # 多个板块，展示选择菜单
    print("\n" + "=" * 50)
    print("  [排行榜板块]")
    print("=" * 50)
    for i, sec in enumerate(sections, 1):
        print(f"  {i}. {sec['name']}")
    print(f"  0. 返回主菜单")
    print("=" * 50)

    choice = input("\n请选择板块 (序号/0): ").strip()
    if choice == "0":
        return

    if choice.isdigit():
        idx = int(choice)
        if 1 <= idx <= len(sections):
            sec = sections[idx - 1]
            section_url = BASE_URL + sec["url"]
            books, total = fetch_book_list_page(section_url)
            if books:
                # 构造该板块的翻页 URL 生成器
                def make_fetch(section_url, sec):
                    base = sec["url"].rstrip("/")
                    def fetcher(page):
                        url = section_url if page == 1 else f"{BASE_URL}{base}/{page}.html"
                        return fetch_book_list_page(url)
                    return fetcher
                fetcher = make_fetch(section_url, sec)
                show_list(books, total, 1, section_url, fetcher, sec["name"])
        else:
            print("无效序号。")
    else:
        print("无效输入。")


def search_novels():
    """搜索小说入口。"""
    keyword = input("\n请输入搜索关键词（书名/作者）: ").strip()
    if not keyword:
        print("关键词不能为空。")
        return

    books, total = parse_search_results(keyword, 1)
    if not books:
        print("未找到任何书籍。")
        return

    def fetcher(page):
        return parse_search_results(keyword, page)

    show_list(books, total, 1, f"/i/sor.aspx?key={keyword}", fetcher, f"搜索: {keyword}")


def show_list(books: list[dict], total_pages: int, current_page: int,
              list_url: str, fetch_func, source: str):
    """
    通用书籍列表展示和翻页交互。

    Args:
        books: 当前页书籍列表
        total_pages: 总页数
        current_page: 当前页
        list_url: 列表基础 URL（不含页码，用于翻页）
        fetch_func: (page) -> (books, total_pages)
        source: 来源描述
    """
    print(f"\n{'=' * 60}")
    print(f"  {source} (第 {current_page} 页，共 {total_pages} 页，共 {len(books)} 本)")
    print(f"{'=' * 60}")

    for i, book in enumerate(books, 1):
        author_str = f" | 作者: {book['author']}" if book['author'] else ""
        info_str = f" | {book['info']}" if book['info'] else ""
        print(f"  {i:>3}. 《{book['title']}》{author_str}{info_str}")

    print(f"{'=' * 60}")
    print("  输入序号选择书籍下载")
    print(f"  n = 下一页 | p = 上一页 | 0 = 返回")
    print(f"{'=' * 60}")

    user_input = input("\n请选择 (序号/n/p/0): ").strip()

    if user_input == "0":
        return
    elif user_input.lower() == "n":
        if current_page < total_pages:
            new_books, new_total = fetch_func(current_page + 1)
            if new_books:
                show_list(new_books, new_total, current_page + 1, list_url, fetch_func, source)
            else:
                print("获取下一页失败。")
                show_list(books, total_pages, current_page, list_url, fetch_func, source)
        else:
            print("已经是最后一页了。")
            show_list(books, total_pages, current_page, list_url, fetch_func, source)
    elif user_input.lower() == "p":
        if current_page > 1:
            new_books, new_total = fetch_func(current_page - 1)
            if new_books:
                show_list(new_books, new_total, current_page - 1, list_url, fetch_func, source)
            else:
                print("获取上一页失败。")
                show_list(books, total_pages, current_page, list_url, fetch_func, source)
        else:
            print("已经是第一页了。")
            show_list(books, total_pages, current_page, list_url, fetch_func, source)
    elif user_input.isdigit():
        idx = int(user_input)
        if 1 <= idx <= len(books):
            selected = books[idx - 1]
            print(f"\n已选择: 《{selected['title']}》")
            download_novel(selected["url"])
            # 下载完成后重新显示列表
            new_books, new_total = fetch_func(current_page)
            if new_books:
                show_list(new_books, new_total, current_page, list_url, fetch_func, source)
        else:
            print("无效序号，请重新选择。")
            show_list(books, total_pages, current_page, list_url, fetch_func, source)
    else:
        print("无效输入，请重新选择。")
        show_list(books, total_pages, current_page, list_url, fetch_func, source)


def main():
    """主函数入口。"""
    print("\n" + "=" * 50)
    print("  速读谷小说下载器 (sudugu.org)")
    print("=" * 50)

    while True:
        print("\n" + "-" * 50)
        print("  主菜单")
        print("-" * 50)
        print("  1. 查看排行榜")
        print("  2. 搜索小说")
        print("  0. 退出")
        print("-" * 50)

        choice = input("\n请选择功能 (0-2): ").strip()

        if choice == "0":
            print("\n再见！")
            break
        elif choice == "1":
            show_ranking_menu()
        elif choice == "2":
            search_novels()
        else:
            print("无效选择，请输入 0-2。")


if __name__ == "__main__":
    main()
