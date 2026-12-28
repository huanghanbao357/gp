# -*- coding: utf-8 -*-
# 旺旺影视 (https://vip.wwgz.cn:5200) TVBox / CatVod Python 源
# 2026-12-16 按真实页面校准：分类/列表 globalPicList、详情 leftTabBox+numList
# （选集倒序排列，需反转）、播放页内嵌 mac_url 直链 m3u8。
# 注：站点自身搜索模板缺失（返回“缺少文件 vod_search.html”），搜索暂无结果，
#     非本源问题；站方修复后本源搜索解析可直接生效。
import html
import re
import sys
from urllib.parse import quote, urljoin

sys.path.append("..")
try:
    from base.spider import Spider as BaseSpider
except Exception:
    class BaseSpider(object):
        def fetch(self, url, headers=None, **kwargs):
            raise RuntimeError("no fetch available")

        def post(self, url, data=None, headers=None, **kwargs):
            raise RuntimeError("no post available")


class Spider(BaseSpider):

    # --- urllib 请求层:覆盖宿主 FongMi self.fetch,忘川里不再走宿主网络接口 ---
    def fetch(self, url, headers=None, **kw):
        import gzip as _gz, ssl as _ssl
        from urllib.request import Request as _Req, urlopen as _open
        from urllib.error import HTTPError as _HE
        timeout = kw.get("timeout", 15)
        if isinstance(timeout, (list, tuple)):
            timeout = timeout[-1]
        data = kw.get("data")
        if isinstance(data, dict):
            from urllib.parse import urlencode as _ue
            data = _ue(data).encode()
        elif isinstance(data, str):
            data = data.encode()
        req = _Req(url, data=data, headers=headers or {})
        try:
            with _open(req, timeout=timeout) as r:
                raw, code, final = r.read(), getattr(r, "status", 200), r.geturl()
        except _HE as e:
            raw, code, final = e.read(), e.code, url
        except Exception:
            ctx = _ssl._create_unverified_context()
            with _open(req, timeout=timeout, context=ctx) as r:
                raw, code, final = r.read(), getattr(r, "status", 200), r.geturl()
        if raw[:2] == b"\x1f\x8b":
            try:
                raw = _gz.decompress(raw)
            except Exception:
                pass
        class _R(object):
            pass
        o = _R()
        o.content = raw
        o.text = raw.decode("utf-8", "ignore")
        o.status_code = code
        o.url = final
        return o

    def post(self, url, data=None, headers=None, **kw):
        return self.fetch(url, headers=headers, data=data, **kw)

    HOST = "https://vip.wwgz.cn:5200"
    UA = ("Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 "
          "(KHTML, like Gecko) Chrome/130.0.0.0 Mobile Safari/537.36")
    CLASSES = [
        {"type_id": "12", "type_name": "国产剧"},
        {"type_id": "1", "type_name": "电影"},
        {"type_id": "2", "type_name": "电视剧"},
        {"type_id": "3", "type_name": "综艺"},
        {"type_id": "4", "type_name": "动漫"},
        {"type_id": "26", "type_name": "短剧"},
    ]

    def getName(self):
        return "旺旺影视"

    def init(self, extend=""):
        self.headers = {"User-Agent": self.UA, "Referer": self.HOST + "/"}

    def isVideoFormat(self, url):
        return bool(re.search(r"\.(m3u8|mp4|flv|mkv)(\?|$)", url or ""))

    def manualVideoCheck(self):
        return False

    # ---------- 请求 ----------
    def _headers(self):
        return getattr(self, "headers", None) or {
            "User-Agent": self.UA, "Referer": self.HOST + "/"}


    @staticmethod
    def _read(resp):
        try:
            return resp.read().decode("utf-8", "ignore")
        except Exception as e:  # IncompleteRead 等：用已读到的部分
            partial = getattr(e, "partial", b"") or b""
            if partial:
                return partial.decode("utf-8", "ignore")
            raise

    def _get(self, url):
        if not url.startswith("http"):
            url = urljoin(self.HOST + "/", url)
        # 站点偶发返回极短响应/截断，短响应重试最多 3 次
        last = ""
        for _ in range(3):
            try:
                rsp = self.fetch(url, headers=self._headers())
                if rsp.text and len(rsp.text) >= 2000:
                    return rsp.text
                last = rsp.text or last
            except Exception:
                pass
            from urllib.request import Request, urlopen
            req = Request(url, headers=self._headers())
            try:
                with urlopen(req, timeout=20) as resp:
                    last = self._read(resp)
            except Exception:
                try:
                    import ssl
                    ctx = ssl._create_unverified_context()
                    with urlopen(req, timeout=20, context=ctx) as resp:
                        last = self._read(resp)
                except Exception:
                    pass
            if len(last) >= 2000:
                return last
        return last

    def _post(self, url, data):
        try:
            rsp = self.post(url, data=data, headers=self._headers())
            if rsp.text:
                return rsp.text
        except Exception:
            pass
        from urllib.parse import urlencode
        from urllib.request import Request, urlopen
        req = Request(url, data=urlencode(data).encode(),
                      headers=self._headers())
        try:
            with urlopen(req, timeout=20) as resp:
                return self._read(resp)
        except Exception:
            import ssl
            ctx = ssl._create_unverified_context()
            with urlopen(req, timeout=20, context=ctx) as resp:
                return self._read(resp)

    # ---------- 解析工具 ----------
    @staticmethod
    def _clean(text):
        text = re.sub(r"<[^>]+>", "", text or "")
        return html.unescape(text).replace("\xa0", " ").strip()

    @staticmethod
    def _first(pattern, text, default=""):
        m = re.search(pattern, text or "", re.S | re.I)
        return m.group(1).strip() if m else default

    def _parse_list(self, page_html):
        items, seen = [], set()
        for block in re.findall(
                r'<li>\s*<a href="([^"]*vod-detail[^"]*)"[^>]*>(.*?)</a>\s*</li>',
                page_html or "", re.S | re.I):
            link, inner = block
            if link in seen:
                continue
            seen.add(link)
            title = self._clean(
                self._first(r'class="sTit"[^>]*>(.*?)</span>', inner))
            if not title:
                continue
            pic = (self._first(r'data-echo="([^"]+)"', inner)
                   or self._first(r'data-src="([^"]+)"', inner)
                   or self._first(r'<img[^>]+src="([^"]+)"', inner))
            if pic.startswith("//"):
                pic = "https:" + pic
            pic = pic.replace("https://pic.lzzypic.com",
                              "https://img.lzzyimg.com")
            remarks = self._clean(
                self._first(r'class="sBottom"[^>]*>(.*?)</span>\s*</div>',
                            inner)
                or self._first(r'class="sBottom"[^>]*>(.*?)</span>', inner))
            remarks = re.sub(r"\d+\.\d+$", "", remarks).strip()
            items.append({
                "vod_id": urljoin(self.HOST + "/", link),
                "vod_name": title,
                "vod_pic": pic,
                "vod_remarks": remarks,
                "vod_year": "",
                "vod_actor": "",
                "vod_content": "",
            })
        return items

    # ---------- TVBox 接口 ----------
    def homeContent(self, filter):
        result = {"class": self.CLASSES, "list": []}
        try:
            result["list"] = self._parse_list(self._get(self.HOST + "/"))
        except Exception:
            pass
        return result

    def homeVideoContent(self):
        return {"list": self.homeContent(False)["list"]}

    def categoryContent(self, tid, pg, filter, extend):
        pg = int(pg or 1)
        items = []
        try:
            url = "{}/vod-list-id-{}-pg-{}.html".format(self.HOST, tid, pg)
            items = self._parse_list(self._get(url))
        except Exception:
            pass
        return {
            "list": items,
            "page": pg,
            "pagecount": pg + 1 if items else pg,
            "limit": len(items) or 30,
            "total": 9999 if items else 0,
        }

    def detailContent(self, ids):
        detail_url = str(ids[0]) if ids else ""
        page = self._get(detail_url)
        title = (self._first(r"<title>《([^》]+)》", page)
                 or self._first(r'<img[^>]+alt="([^"]+)"', page))
        pic = self._first(r'<img[^>]+src="([^"]+)"', page)
        if pic.startswith("//"):
            pic = "https:" + pic
        year = self._clean(self._first(
            r"年代：\s*<em>(.*?)</em>", page))
        content = self._clean(self._first(
            r'class="detail-con".*?<p>(.*?)</p>', page))
        content = re.sub(r"^简\s*介：", "", content).strip()
        actor = self._clean(self._first(
            r'class="sDes"[^>]*>(.*?)</', page)).replace("主演：", "").strip()

        tab_box = self._first(
            r'id="leftTabBox"[^>]*>(.*)', page) or page
        line_names = [self._clean(t) for t in re.findall(
            r'<div class="hd"><ul>(.*?)</ul>', tab_box, re.S | re.I)
            for t in re.findall(r"<li>(.*?)</li>", t, re.S | re.I)]
        groups = []
        for num_list in re.findall(
                r'class="numList"[^>]*>(.*?)</ul>', tab_box, re.S | re.I):
            eps = []
            for href, name in re.findall(
                    r'<a href="([^"]*vod-play[^"]*)"[^>]*>(.*?)</a>',
                    num_list, re.S | re.I):
                name = self._clean(name)
                if name:
                    eps.append((name, urljoin(self.HOST + "/", href)))
            eps.reverse()  # 站点选集倒序排列
            if eps:
                groups.append(eps)
        if not line_names:
            line_names = ["线路{}".format(i + 1) for i in range(len(groups))]

        play_from, play_url = [], []
        for name, group in zip(line_names, groups):
            play_from.append(name or "线路")
            play_url.append("#".join(
                "{}${}".format(n.replace("$", "").replace("#", ""), h)
                for n, h in group))

        vod = {
            "vod_id": detail_url,
            "vod_name": title,
            "vod_pic": pic,
            "vod_remarks": "",
            "vod_year": year,
            "vod_actor": actor,
            "vod_director": "",
            "vod_content": content,
            "vod_play_from": "$$$".join(play_from),
            "vod_play_url": "$$$".join(play_url),
        }
        return {"list": [vod]}

    def searchContent(self, key, quick, pg="1"):
        pg = int(pg or 1)
        items = []
        try:
            page = self._post(
                self.HOST + "/index.php?m=vod-search", {"wd": str(key)})
            items = self._parse_list(page)
        except Exception:
            pass
        return {"list": items, "page": pg,
                "pagecount": pg + 1 if items else pg,
                "limit": len(items) or 30,
                "total": len(items)}

    def playerContent(self, flag, id, vipFlags):
        play_url = str(id).strip()
        url, parse = urljoin(self.HOST + "/", play_url), 1
        if self.isVideoFormat(play_url):
            url, parse = play_url, 0
        else:
            try:
                page = self._get(url)
                mac = self._first(
                    r"mac_url\s*=\s*['\"](.*?)['\"]\s*;", page)
                if mac:
                    lines = mac.split("$$$") if "$$$" in mac else [mac]
                    src_m = re.search(r"-src-(\d+)-", play_url)
                    num_m = re.search(r"-num-(\d+)", play_url)
                    src = int(src_m.group(1)) - 1 if src_m else 0
                    num = int(num_m.group(1)) - 1 if num_m else 0
                    line = lines[src] if 0 <= src < len(lines) else lines[0]
                    eps = [e.split("$", 1) for e in line.split("#") if "$" in e]
                    if 0 <= num < len(eps):
                        url, parse = eps[num][1], 0
                    elif eps:
                        url, parse = eps[0][1], 0
                if parse:
                    m = re.search(
                        r"https?://[^\s\"'<>#]+\.(?:m3u8|mp4)"
                        r"(?:\?[^\s\"'<>#]*)?",
                        html.unescape(page).replace("\\/", "/"), re.I)
                    if m:
                        url, parse = m.group(0), 0
            except Exception:
                pass
        return {
            "parse": parse,
            "playUrl": "",
            "url": url,
            "header": {"User-Agent": self.UA, "Referer": self.HOST + "/"},
        }

    def localProxy(self, param):
        return None

    def destroy(self):
        pass
