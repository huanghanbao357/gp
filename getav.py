# -*- coding: utf-8 -*-
import gzip
import html as _html
import json
import re
import time
import urllib.parse
import urllib.request

try:
    from base.spider import Spider as BaseSpider
except Exception:
    class BaseSpider(object):
        def log(self, msg):
            print(msg)

        def fetch(self, url, params=None, cookies=None, headers=None, timeout=15, verify=True):
            import urllib.error
            req = urllib.request.Request(url, headers=headers or {})
            try:
                r = urllib.request.urlopen(req, timeout=timeout)
                data = r.read()
            except urllib.error.HTTPError as e:
                data = e.read()
            if data[:2] == b'\x1f\x8b':
                data = gzip.decompress(data)
            return data.decode('utf-8', 'ignore')


UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/136.0.0.0 Safari/537.36")
HOSTS = ["https://getav.co", "https://getav.net"]
STATIC_HOST = "https://static.worldstatic.com"

CLASSES = [
    ("最新", "latest"),
    ("热门", "hot"),
    ("有码", "censored"),
    ("AI去码", "censored_uc"),
    ("无码", "uncensored"),
    ("FC2", "uncensored_fc2"),
    ("字幕", "subtitle"),
    ("精校字幕", "subtitle_refined"),
    ("机翻字幕", "subtitle_machine"),
    ("4K", "4k"),
    ("新片上市", "new-releases"),
    ("题材", "genres"),
]

# tid -> (path, 固定参数)
CHANNELS = {
    "latest": ("/zh/latest", {"sort": "uploadDate"}),
    "hot": ("/zh/hot", {}),
    "censored": ("/zh/censored", {}),
    "censored_uc": ("/zh/censored", {"source": "uc", "sort": "latest"}),
    "uncensored": ("/zh/uncensored", {}),
    "uncensored_fc2": ("/zh/uncensored", {"source": "fc2"}),
    "subtitle": ("/zh/subtitle", {}),
    "subtitle_refined": ("/zh/subtitle", {"type": "refined"}),
    "subtitle_machine": ("/zh/subtitle", {"type": "machine"}),
    "4k": ("/zh/4k", {}),
    "new-releases": ("/zh/new-releases", {}),
}

# 分类筛选：tid -> [(名称, 覆盖参数)]
CATS = {
    "censored": [("全部", {}), ("AI去码", {"source": "uc", "sort": "latest"})],
    "uncensored": [("全部", {}), ("FC2", {"source": "fc2"})],
    "subtitle": [("全部字幕", {}), ("精校字幕", {"type": "refined"}), ("机翻字幕", {"type": "machine"})],
}

SORTS = [("最新", "uploadDate"), ("最热", "popular"), ("评分", "rating")]
YEARS = [str(y) for y in range(2026, 1999, -1)]
# 来自 /zh/genres 的真实题材 id 与名称（前 120 个），内嵌以避免首页同步请求失败/超时
GENRE_LIST = [
    ("148", "内射"), ("1", "巨乳"), ("35", "已婚妇女"), ("24", "出轨"), ("250", "白天出轨"),
    ("43", "荡妇"), ("187", "熟女"), ("3", "多P"), ("18", "苗条"), ("229", "淫乱真实"),
    ("28", "口交"), ("16", "潮吹"), ("25", "剧情"), ("8", "乳交"), ("36", "女上位"),
    ("27", "花痴"), ("247", "企划"), ("59", "颜射"), ("601", "戏剧"), ("157", "4小时以上作品"),
    ("11", "高潮"), ("12", "姐姐"), ("238", "接吻"), ("31", "白领女性"), ("22", "通奸"),
    ("20", "连裤袜"), ("233", "素人作品"), ("253", "美乳"), ("29", "乳房"), ("230", "大屁股"),
    ("258", "流汗"), ("69", "屁股"), ("79", "恋腿癖"), ("61", "母亲"), ("73", "乱交"),
    ("54", "巨臀"), ("21", "女教师"), ("239", "妹妹"), ("57", "制服"), ("100", "汗流浃背"),
    ("71", "主观视角"), ("68", "姐妹"), ("14", "恋乳癖"), ("240", "美臀"), ("288", "精选综合"),
    ("88", "深喉"), ("191", "合集"), ("19", "羞耻"), ("268", "原作改编"), ("17", "偶像艺人"),
    ("62", "乳液"), ("15", "纪录片"), ("46", "第一人称视角"), ("49", "淫语"), ("234", "偶像"),
    ("267", "巨大阴茎"), ("13", "超乳"), ("97", "原作联动"), ("109", "后宫"), ("78", "足交"),
    ("195", "婆婆"), ("83", "内衣"), ("50", "手交"), ("252", "手淫"), ("39", "大鸡巴・巨根"),
    ("640", "滥交"), ("44", "女上司"), ("48", "美容院"), ("9", "首次亮相"), ("53", "拘束"),
    ("80", "角色扮演"), ("237", "高挑"), ("257", "浴衣"), ("38", "高个"), ("81", "妓女"),
    ("75", "温泉"), ("74", "各种职业"), ("254", "礼仪小姐"), ("132", "后入"), ("163", "其他恋物癖"),
    ("65", "处男"), ("265", "辣妹"), ("64", "按摩"), ("670", "恋乳"), ("96", "女大学生"),
    ("2", "玩具"), ("135", "女生"), ("613", "第一人称摄影"), ("259", "护士"), ("56", "M男"),
    ("261", "短裙"), ("30", "女佣"), ("266", "恋物癖"), ("104", "新娘·年轻妻子"), ("147", "无毛"),
    ("235", "角色扮演者"), ("616", "精选"), ("70", "恋爱"), ("124", "吞精"), ("279", "肛门・肛交"),
    ("167", "女同性恋"), ("99", "立即口交"), ("52", "浴室"), ("198", "眼镜"), ("114", "肛交"),
    ("598", "调教"), ("270", "高跟鞋"), ("130", "情侣"), ("184", "业余"), ("92", "舔阴"),
    ("37", "药物"), ("181", "性奴"), ("87", "SM"), ("47", "学校泳装"), ("45", "偷窥"),
    ("95", "青梅竹马"), ("72", "自慰辅助"), ("354", "DVD多士炉"), ("204", "黑人演员"), ("26", "粉丝感谢·上门"),
]


class Spider(BaseSpider):

    # --- urllib 请求层:覆盖宿主 FongMi self.fetch ---
    def log(self, msg):
        print(msg)

    def fetch(self, url, params=None, cookies=None, headers=None, timeout=15, verify=True):
        import gzip as _gz, ssl as _ssl
        from urllib.request import Request as _Req, urlopen as _open
        from urllib.error import HTTPError as _HE
        from urllib.parse import urlencode as _ue
        if params:
            url = url + ("&" if "?" in url else "?") + _ue(params)
        h = dict(headers or {})
        if cookies:
            h["Cookie"] = "; ".join("%s=%s" % kv for kv in cookies.items()) if isinstance(cookies, dict) else str(cookies)
        req = _Req(url, headers=h)
        try:
            with _open(req, timeout=timeout) as r:
                data = r.read()
        except _HE as e:
            data = e.read()
        except Exception:
            ctx = _ssl._create_unverified_context()
            with _open(req, timeout=timeout, context=ctx) as r:
                data = r.read()
        if data[:2] == b"\x1f\x8b":
            try:
                data = _gz.decompress(data)
            except Exception:
                pass
        return data.decode("utf-8", "ignore")

    def __init__(self, *args, **kwargs):
        try:
            super(Spider, self).__init__(*args, **kwargs)
        except Exception:
            pass
        self.host = None

    def getName(self):
        return "GetAV"

    def init(self, extend=""):
        self.log("GetAV init")
        return

    # ------------------------------------------------------------------ 请求
    def _headers(self, referer=None):
        return {
            "User-Agent": UA,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "zh-CN,zh;q=0.9",
            "Accept-Encoding": "gzip",
            "Referer": referer or (self.host or HOSTS[0]) + "/zh",
        }

    @staticmethod
    def _as_text(obj):
        if obj is None:
            return ""
        if isinstance(obj, bytes):
            return obj.decode("utf-8", "ignore")
        if isinstance(obj, str):
            return obj
        for attr in ("text", "content", "body"):
            val = getattr(obj, attr, None)
            if isinstance(val, bytes):
                return val.decode("utf-8", "ignore")
            if isinstance(val, str):
                return val
        return ""

    def _fetch_once(self, url):
        headers = self._headers()
        try:
            res = self.fetch(url, headers=headers, timeout=20)
        except TypeError:
            try:
                res = self.fetch(url, headers=headers)
            except Exception:
                res = None
        except Exception:
            res = None
        status = getattr(res, "status_code", None)
        text = self._as_text(res) if not (isinstance(status, int) and status >= 400) else ""
        if text and len(text) > 500:
            return text
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=25) as rsp:
                raw = rsp.read()
            if raw[:2] == b'\x1f\x8b' or (rsp.headers.get("Content-Encoding") or "").lower() == "gzip":
                try:
                    raw = gzip.decompress(raw)
                except Exception:
                    pass
            text = raw.decode("utf-8", "ignore")
            if text:
                return text
        except Exception:
            pass
        return ""

    def _get(self, path, params=None):
        qs = urllib.parse.urlencode(params) if params else ""
        sleep = 1.2
        for attempt in range(4):
            base = self.host or HOSTS[attempt % len(HOSTS)]
            url = base + path + (("?" + qs) if qs else "")
            text = self._fetch_once(url)
            if text:
                self.host = base
                return text
            self.host = None
            time.sleep(sleep)
            sleep *= 1.5
        self.log("get failed: %s" % path)
        return ""

    # ------------------------------------------------------------------ 解析
    @staticmethod
    def _as_dict(obj):
        if isinstance(obj, dict):
            return obj
        if isinstance(obj, str) and obj.strip():
            try:
                val = json.loads(obj)
                if isinstance(val, dict):
                    return val
            except Exception:
                pass
        return {}

    @staticmethod
    def _as_list(obj):
        if isinstance(obj, (list, tuple)):
            return list(obj)
        if isinstance(obj, str) and obj.strip():
            try:
                val = json.loads(obj)
                if isinstance(val, (list, tuple)):
                    return list(val)
                if isinstance(val, str):
                    return [val]
            except Exception:
                pass
            return [obj]
        return []

    @staticmethod
    def _clean(text):
        if not text:
            return ""
        text = re.sub(r'<script.*?</script>', ' ', text, flags=re.S | re.I)
        text = re.sub(r'<style.*?</style>', ' ', text, flags=re.S | re.I)
        text = re.sub(r'<[^>]+>', ' ', text)
        return re.sub(r'\s+', ' ', _html.unescape(text)).strip()

    @staticmethod
    def _pic(url):
        if not url:
            return ""
        url = _html.unescape(url)
        m = re.match(r'(https://static\.worldstatic\.com)/images/cover/thumb/(.+)_thumb\.(?:avif|jpg|webp)(?:\?.*)?$', url)
        if m:
            return m.group(1) + '/images/cover/' + m.group(2) + '.jpg'
        if url.startswith('/'):
            return STATIC_HOST + url
        return url

    def _parse_cards(self, html):
        videos = []
        seen = set()
        if not html:
            return videos
        for chunk in re.split(r'<div class="group relative isolate cursor-pointer', html)[1:]:
            m = re.search(r'href="(?:https?://[^"/]+)?/zh/videos/([^"?#]+)"', chunk)
            if not m:
                continue
            slug = m.group(1).strip("/")
            if not slug or slug in seen:
                continue
            img = re.search(r'<img[^>]+src="([^"]+)"', chunk)
            alt = re.search(r'<img[^>]+alt="([^"]*)"', chunk)
            title = re.search(r'<h3[^>]*title="([^"]*)"', chunk)
            badge = re.search(r'<div aria-label="([^"]+)"[^>]*>.*?<span[^>]*>([^<]+)</span>', chunk, re.S)
            dur = re.search(r'backdrop-blur-sm z-20">([^<]+)<', chunk)
            name = _html.unescape(title.group(1) if title else (alt.group(1) if alt else ""))
            if not name:
                continue
            remarks = " ".join(x for x in (
                badge.group(2).strip() if badge else "",
                dur.group(1).strip() if dur else "",
            ) if x)
            seen.add(slug)
            videos.append({
                "vod_id": slug,
                "vod_name": name,
                "vod_pic": self._pic(img.group(1) if img else ""),
                "vod_remarks": remarks,
            })
        return videos

    @staticmethod
    def _pagecount(html, pg):
        pages = [int(x) for x in re.findall(r'page=(\d+)', html or "")]
        pages = [p for p in pages if 0 < p < 100000]
        return max(max(pages), pg) if pages else pg

    def _quick(self, path, params=None, timeout=6):
        qs = urllib.parse.urlencode(params) if params else ""
        base = self.host or HOSTS[0]
        url = base + path + (("?" + qs) if qs else "")
        headers = self._headers()
        try:
            res = self.fetch(url, headers=headers, timeout=timeout)
        except TypeError:
            try:
                res = self.fetch(url, headers=headers)
            except Exception:
                res = None
        except Exception:
            res = None
        status = getattr(res, "status_code", None)
        text = self._as_text(res) if not (isinstance(status, int) and status >= 400) else ""
        if text and len(text) > 500:
            self.host = base
            return text
        return ""

    # ------------------------------------------------------------------ 首页
    def homeContent(self, filter):
        classes = [{"type_name": n, "type_id": tid} for n, tid in CLASSES]
        try:
            genre_filter = {
                "key": "genre", "name": "剧情",
                "value": [{"n": "全部", "v": ""}] + [{"n": n, "v": i} for i, n in GENRE_LIST],
            }
            year_filter = {
                "key": "year", "name": "年份",
                "value": [{"n": "全部", "v": ""}] + [{"n": y, "v": y} for y in YEARS],
            }
            sort_filter = {
                "key": "sort", "name": "排序",
                "value": [{"n": "默认", "v": ""}] + [{"n": n, "v": v} for n, v in SORTS],
            }
            filters = {}
            for _, tid in CLASSES:
                items = []
                if tid in CATS:
                    items.append({
                        "key": "cat", "name": "分类",
                        "value": [{"n": n, "v": v} for n, v in
                                  [(name, json.dumps(p, ensure_ascii=False)) for name, p in CATS[tid]]],
                    })
                items.append(genre_filter)
                items.append(year_filter)
                items.append(sort_filter)
                filters[tid] = items
        except Exception as e:
            self.log("homeContent filters error: %s" % e)
            filters = {}
        videos = []
        try:
            videos = self._parse_cards(self._quick("/zh/latest", {"sort": "uploadDate", "page": "1"}))[:20]
        except Exception as e:
            self.log("homeContent list error: %s" % e)
        return {"class": classes, "filters": filters, "list": videos}

    def homeVideoContent(self):
        try:
            return {"list": self._parse_cards(self._quick("/zh/latest", {"sort": "uploadDate", "page": "1"}))[:20]}
        except Exception as e:
            self.log("homeVideoContent error: %s" % e)
            return {"list": []}

    # ------------------------------------------------------------------ 分类
    def categoryContent(self, tid, pg, filter, extend):
        try:
            pg = max(int(pg), 1)
        except Exception:
            pg = 1
        extend = self._as_dict(extend)
        tid = (tid or "latest").strip()
        cat = extend.get("cat") or ""
        genre = str(extend.get("genre") or "").strip()
        year = str(extend.get("year") or "").strip()
        sort = str(extend.get("sort") or "").strip()

        if tid == "genres":
            path = "/zh/genres/" + (genre or "1")
            params = {}
        else:
            path, fixed = CHANNELS.get(tid, CHANNELS["latest"])
            params = dict(fixed)
            if cat:
                try:
                    override = json.loads(cat)
                    if isinstance(override, dict):
                        params.update(override)
                except Exception:
                    pass
        if year:
            params["year"] = year
        if sort:
            params["sort"] = sort
        params["page"] = str(pg)

        html = self._get(path, params)
        videos = self._parse_cards(html)
        if not videos:
            self.log("category empty: tid=%s path=%s params=%s" % (tid, path, params))
        pagecount = self._pagecount(html, pg)
        return {
            "list": videos,
            "page": pg,
            "pagecount": pagecount,
            "limit": len(videos),
            "total": pagecount * len(videos) if videos else 0,
        }

    def searchContent(self, key, quick, pg="1"):
        try:
            pg = max(int(pg), 1)
        except Exception:
            pg = 1
        params = {"q": key}
        if pg > 1:
            params["page"] = str(pg)
        html = self._get("/zh/search", params)
        videos = self._parse_cards(html)
        return {"list": videos, "page": pg, "pagecount": self._pagecount(html, pg)}

    # ------------------------------------------------------------------ 详情
    @staticmethod
    def _next_buf(html):
        parts = re.findall(r'self\.__next_f\.push\(\[1,("(?:[^"\\]|\\.)*")\]\)', html, re.S)
        out = []
        for p in parts:
            try:
                out.append(json.loads(p))
            except Exception:
                pass
        return "".join(out)

    @staticmethod
    def _obj_at(text, start):
        depth = 0
        instr = False
        esc = False
        for j in range(start, len(text)):
            c = text[j]
            if instr:
                if esc:
                    esc = False
                elif c == '\\':
                    esc = True
                elif c == '"':
                    instr = False
            else:
                if c == '"':
                    instr = True
                elif c == '{':
                    depth += 1
                elif c == '}':
                    depth -= 1
                    if depth == 0:
                        return text[start:j + 1]
        return ""

    def _detail(self, slug):
        html = self._get("/zh/videos/" + urllib.parse.quote(slug))
        if not html:
            return {}, []
        buf = self._next_buf(html)
        movie = {}
        pos = buf.find('"movie":{')
        if pos >= 0:
            raw = self._obj_at(buf, pos + len('"movie":'))
            if raw:
                try:
                    movie = json.loads(raw)
                except Exception:
                    movie = {}
        sources = re.findall(r'"type":"((?:raw|uc-u)_\d+p)","url":"([^"]+)"', buf)
        if not sources:
            sources = re.findall(r'"type":"([a-z0-9_-]+)","url":"(https://static\.worldstatic\.com/cdn/assets/deliveries/[^"]+)"', buf)
        return movie, sources

    def _playlist(self, sources):
        order = ["1080p", "720p", "480p", "240p"]
        groups = {"raw": {}, "uc-u": {}}
        for stype, url in sources:
            url = _html.unescape(url).replace("\\/", "/")
            m = re.match(r'(raw|uc-u)_(\d+p)$', stype)
            if not m:
                continue
            groups[m.group(1)][m.group(2)] = url
        froms = []
        urls = []
        for key, label in (("raw", "无码"), ("uc-u", "AI去码")):
            res_map = groups[key]
            if not res_map:
                continue
            eps = []
            for res in order:
                if res in res_map:
                    eps.append("%s$%s" % (res[:-1].upper(), res_map[res]))
            if eps:
                froms.append(label)
                urls.append("#".join(eps))
        return "$$$".join(froms), "$$$".join(urls)

    def detailContent(self, ids):
        ids = self._as_list(ids)
        vod_id = ids[0] if ids else ""
        vod_id = str(vod_id or "").strip()
        if "/" in vod_id:
            vod_id = vod_id.rstrip("/").split("/")[-1]
        movie, sources = self._detail(vod_id)
        if not movie:
            return {"list": []}

        title = movie.get("title") or ""
        img = movie.get("localImg") or movie.get("img") or ""
        if img and img.startswith("/"):
            img = STATIC_HOST + img
        date = movie.get("date") or ""
        year = date[:4] if len(date) >= 4 and date[:4].isdigit() else ""
        stars = [s.get("name") for s in (movie.get("stars") or []) if isinstance(s, dict) and s.get("name")]
        director = movie.get("director")
        director_name = director.get("name") if isinstance(director, dict) else ""
        genres = [g.get("name") for g in (movie.get("genres") or []) if isinstance(g, dict) and g.get("name")]
        content = movie.get("description") or movie.get("plot") or ""
        rating = movie.get("rating")
        remarks = ("%.1f分" % float(rating)) if isinstance(rating, (int, float)) else ""
        play_from, play_url = self._playlist(sources)

        vod = {
            "vod_id": vod_id,
            "vod_name": title,
            "vod_pic": img,
            "vod_remarks": remarks,
            "type_name": " / ".join(genres),
            "vod_year": year,
            "vod_area": "日本",
            "vod_actor": " / ".join(stars),
            "vod_director": director_name or "",
            "vod_content": self._clean(content),
            "vod_play_from": play_from,
            "vod_play_url": play_url,
            "vod_tag": "",
        }
        return {"list": [vod]}

    # ------------------------------------------------------------------ 播放
    def playerContent(self, flag, id, vipFlags):
        url = str(id or "").strip()
        if not url.startswith("http"):
            slug = url.rstrip("/").split("/")[-1]
            movie, sources = self._detail(slug)
            play_from, play_url = self._playlist(sources)
            first = play_url.split("$$$")[0].split("#")[0] if play_url else ""
            url = first.split("$", 1)[1] if "$" in first else ""
        if not url:
            return {"parse": 0, "playUrl": "", "url": ""}
        return {
            "parse": 0,
            "playUrl": "",
            "url": url,
            "header": json.dumps({
                "User-Agent": UA,
                "Referer": HOSTS[0] + "/zh",
                "Accept": "*/*",
            }),
        }


if __name__ == "__main__":
    import os
    import sys

    def check_play(soup):
        url = soup.get("url") if isinstance(soup, dict) else ""
        if not url:
            return "FAIL 无地址"
        req = urllib.request.Request(url, headers={"User-Agent": UA, "Referer": HOSTS[0] + "/zh"})
        try:
            with urllib.request.urlopen(req, timeout=25) as rsp:
                head = rsp.read(64).decode("utf-8", "ignore")
            ok = rsp.status == 200 and head.startswith("#EXTM3U")
            return "OK HLS #EXTM3U" if ok else "FAIL 非 HLS: %r" % head[:40]
        except Exception as exc:
            return "FAIL %s %s" % (type(exc).__name__, exc)

    if "--selftest" not in sys.argv:
        print("usage: python3 %s --selftest" % os.path.basename(__file__))
        sys.exit(0)

    sp = Spider()
    sp.init()
    failed = 0

    home = sp.homeContent(False)
    ok = len(home.get("class", [])) >= 8 and len(home.get("filters", {})) >= 8
    print("[1] homeContent -> %s | 分类 %d 个, 推荐 %d 条, 筛选键 %s" % (
        "OK" if ok else "FAIL", len(home.get("class", [])), len(home.get("list", [])),
        sorted(home.get("filters", {}).get("latest", [{}])[0].keys()) if home.get("filters") else []))
    failed += 0 if ok else 1
    if home.get("list"):
        v = home["list"][0]
        print("    首个: %s | %s | %s | %s" % (v["vod_id"], v["vod_name"][:24], v["vod_remarks"], v["vod_pic"][-40:]))

    tests = [
        ("latest", 1, {}),
        ("censored_uc", 1, {}),
        ("uncensored_fc2", 2, {}),
        ("subtitle_refined", 1, {}),
        ("subtitle_machine", 1, {}),
        ("genres", 2, {"genre": "1", "year": "2025", "sort": "rating"}),
        ("censored", 2, {"cat": json.dumps({"source": "uc", "sort": "latest"}), "year": "2024"}),
        ("censored", 1, json.dumps({"cat": "", "genre": "", "year": "", "sort": ""})),
    ]
    first_video = None
    for tid, pg, extend in tests:
        c = sp.categoryContent(tid, pg, False, extend)
        lst = c.get("list", [])
        ok = len(lst) > 0 and all(k in lst[0] for k in ("vod_id", "vod_name", "vod_pic", "vod_remarks"))
        print("[2] categoryContent %-18s pg=%s -> %s | %d 条, pagecount %s%s" % (
            tid, pg, "OK" if ok else "FAIL", len(lst), c.get("pagecount"),
            (" | 首条 " + lst[0]["vod_id"]) if lst else ""))
        failed += 0 if ok else 1
        if lst and first_video is None:
            first_video = lst[0]["vod_id"]

    if first_video:
        detail = sp.detailContent(json.dumps([first_video])).get("list", [{}])[0]
        need = ("vod_name", "vod_pic", "vod_year", "vod_area", "vod_actor",
                "vod_director", "vod_content", "vod_play_from", "vod_play_url")
        ok = bool(detail.get("vod_name")) and bool(detail.get("vod_play_url"))
        print("[3] detailContent %s -> %s" % (first_video, "OK" if ok else "FAIL"))
        for k in need:
            print("    %-12s %s" % (k, str(detail.get(k, ""))[:70]))
        failed += 0 if ok else 1
    else:
        print("[3] detailContent -> FAIL 无样本")
        detail = {}
        failed += 1

    if detail:
        play = sp.playerContent("无码", detail["vod_id"], [])
        res = check_play(play)
        ok = res.startswith("OK")
        print("[4] playerContent -> %s | %s" % ("OK" if ok else "FAIL", res))
        failed += 0 if ok else 1
    else:
        print("[4] playerContent -> FAIL 无样本")
        failed += 1

    print("RESULT: %s" % ("ALL OK" if failed == 0 else "%d FAIL" % failed))
    sys.exit(0 if failed == 0 else 1)
