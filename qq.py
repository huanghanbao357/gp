#!/usr/bin/python
# -*- coding: utf-8 -*-
# TVBox / 影视壳子 Python 源：腾讯视频
# 分类/首页：抓 v.qq.com 频道页公开片单（片名/封面/cid）
# 搜索：腾讯视频搜索接口，失败自动换必应 site:v.qq.com 兜底
# 详情：腾讯详情接口拿选集，失败就给官方专辑页一集
# 播放：parse=1 交给壳子嗅探官方播放页（免费/已登录可看的内容）；
#       不接第三方解析、不破 VIP 付费。
import html as html_lib
import json
import re
import sys
import uuid
from urllib.parse import quote, unquote

sys.path.append("..")
try:
    from base.spider import Spider as BaseSpider
except Exception:
    class BaseSpider(object):
        def fetch(self, url, headers=None, **kw):
            raise RuntimeError("no base spider")
        def log(self, *a):
            print(*a)


class Spider(BaseSpider):
    HOST = "https://v.qq.com"
    HEADERS = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36",
        "Referer": "https://v.qq.com/",
        "Accept-Language": "zh-CN,zh;q=0.9",
    }
    # type_id = 腾讯频道 slug
    CATS = [
        ("movie", "电影"),
        ("tv", "电视剧"),
        ("variety", "综艺"),
        ("cartoon", "动漫"),
        ("child", "少儿"),
        ("doco", "纪录片"),
        ("music", "音乐"),
    ]

    def getName(self):
        return "腾讯视频"

    def init(self, extend=""):
        pass

    def getDependence(self):
        return []

    def isVideoFormat(self, url):
        return bool(re.search(r"\.(mp4|m3u8)(\?|$)", url or "", re.I))

    def manualVideoCheck(self):
        return False

    def destroy(self):
        pass

    def localProxy(self, param):
        return None

    # ---------- 网络 ----------
    def _fetch_text(self, url, data=None, headers=None):
        hdrs = dict(self.HEADERS)
        if headers:
            hdrs.update(headers)
        # 先用壳子的 fetch（GET）
        if data is None:
            try:
                rsp = self.fetch(url, headers=hdrs)
                text = getattr(rsp, "text", "") or ""
                if text:
                    return text
            except Exception:
                pass
        try:
            import urllib.request
            body = None
            if data is not None:
                body = data if isinstance(data, (bytes, str)) else json.dumps(data)
                if isinstance(body, str):
                    body = body.encode("utf-8")
                hdrs.setdefault("Content-Type", "application/json")
            req = urllib.request.Request(url, data=body, headers=hdrs)
            with urllib.request.urlopen(req, timeout=8) as r:
                return r.read().decode("utf-8", "ignore")
        except Exception:
            return ""

    def _clean(self, s):
        s = html_lib.unescape(re.sub(r"<[^>]+>", "", s or ""))
        return re.sub(r"\s+", " ", s).strip()

    def _vod_id(self, cid, name="", pic=""):
        # 把片名/封面带上，详情接口挂了也能正常显示
        return "|".join([cid, quote(name or "", safe=""), quote(pic or "", safe="")])

    def _parse_vod_id(self, vod_id):
        parts = (vod_id or "").split("|")
        cid = parts[0].strip()
        m = re.search(r"(mz[a-z0-9]+)", cid)
        if m:
            cid = m.group(1)
        name = unquote(parts[1]) if len(parts) > 1 else ""
        pic = unquote(parts[2]) if len(parts) > 2 else ""
        return cid, name, pic

    # ---------- 频道片单 ----------
    def _parse_channel(self, page_html):
        items, seen = [], set()
        text = page_html or ""
        # 频道页 SSR 里每条是 cid:"mz..." ... coverPic/smallCoverPic ... mzTitle:"..."
        starts = [m.start() for m in re.finditer(r'cid:"(mz[a-z0-9]+)"', text)]
        for i, pos in enumerate(starts):
            end = starts[i + 1] if i + 1 < len(starts) else pos + 4000
            block = text[pos:min(end, pos + 4000)]
            cid_m = re.search(r'cid:"(mz[a-z0-9]+)"', block)
            if not cid_m:
                continue
            cid = cid_m.group(1)
            if cid in seen:
                continue
            title_m = re.search(r'mzTitle:"([^"]+)"', block)
            if not title_m:
                continue
            name = self._clean(title_m.group(1))
            if not name:
                continue
            pic_m = (re.search(r'smallCoverPic:"([^"]+)"', block)
                     or re.search(r'coverPic:"([^"]+)"', block))
            pic = pic_m.group(1).replace("\\/", "/") if pic_m else ""
            remark_m = (re.search(r'topicLabel:"([^"]+)"', block)
                        or re.search(r'subTitle:"([^"]+)"', block))
            remarks = self._clean(remark_m.group(1)) if remark_m else ""
            seen.add(cid)
            items.append({
                "vod_id": self._vod_id(cid, name, pic),
                "vod_name": name,
                "vod_pic": pic,
                "vod_remarks": remarks,
            })
        if items:
            return items
        # 兜底：JSON-LD / 普通专辑链接
        for m in re.finditer(
                r'"name":"([^"]+)","url":"https://v\.qq\.com/x/cover/(mz[a-z0-9]+)\.html"(?:,"description":"[^"]*")?(?:,"image":"([^"]+)")?', text):
            name, cid, pic = self._clean(m.group(1)), m.group(2), m.group(3) or ""
            if cid in seen or not name:
                continue
            seen.add(cid)
            items.append({"vod_id": self._vod_id(cid, name, pic),
                          "vod_name": name, "vod_pic": pic, "vod_remarks": ""})
        return items

    def _channel_list(self, slug):
        for _ in range(2):
            items = self._parse_channel(self._fetch_text("%s/channel/%s" % (self.HOST, slug)))
            if items:
                return items
        return []

    # ---------- TVBox 接口 ----------
    def homeContent(self, filter):
        return {
            "class": [{"type_id": tid, "type_name": name} for tid, name in self.CATS],
            "filters": {},
            "list": self._channel_list("movie"),
        }

    def homeVideoContent(self):
        return {"list": self._channel_list("movie")}

    def categoryContent(self, tid, pg, filter, extend):
        try:
            page = max(1, int(pg))
        except Exception:
            page = 1
        slug = (tid or "movie").strip() or "movie"
        items = self._channel_list(slug) if page == 1 else []
        return {"list": items, "page": page, "pagecount": 1,
                "limit": len(items) or 30, "total": len(items)}

    # ---------- 搜索 ----------
    def _walk_collect(self, obj, items, seen):
        if isinstance(obj, dict):
            cid = obj.get("cid") or obj.get("id") or ""
            title = (obj.get("title") or obj.get("name") or obj.get("mz_title")
                     or obj.get("video_title") or "")
            if isinstance(cid, str) and re.fullmatch(r"mz[a-z0-9]+", cid) \
                    and isinstance(title, str) and title.strip() and cid not in seen:
                pic = ""
                for k in ("cover_pic", "img", "pic", "cover", "image", "poster", "hz_pic_url", "v_pic_url"):
                    if isinstance(obj.get(k), str) and obj[k].startswith("http"):
                        pic = obj[k]
                        break
                name = self._clean(title)
                seen.add(cid)
                items.append({"vod_id": self._vod_id(cid, name, pic),
                              "vod_name": name, "vod_pic": pic,
                              "vod_remarks": self._clean(str(obj.get("sub_title") or obj.get("year") or ""))})
            for v in obj.values():
                self._walk_collect(v, items, seen)
        elif isinstance(obj, list):
            for v in obj:
                self._walk_collect(v, items, seen)

    def _search_api(self, key, page):
        url = ("https://pbaccess.video.qq.com/trpc.videosearch.search_cgi.http/"
               "HttpSearch/getSearch?video_appid=3000010&vplatform=2")
        body = {
            "version": "24091201", "clientType": 1, "filterValue": "",
            "uuid": str(uuid.uuid4()), "retry": 0, "query": key,
            "pagenum": max(0, page - 1), "isPrefetch": True, "pagesize": 30,
            "queryFrom": 0, "searchDatakey": "", "transInfo": "",
            "isneedQc": True, "preQid": "", "adClientInfo": "",
            "extraInfo": {"isNewMarkLabel": 1, "multi_terminal_pc": 1,
                          "themeType": 1, "sugRelatedIds": "{}", "appVersion": ""},
        }
        text = self._fetch_text(url, data=body)
        items, seen = [], set()
        try:
            self._walk_collect(json.loads(text), items, seen)
        except Exception:
            pass
        return items

    def _search_bing(self, key):
        import base64
        from urllib.parse import parse_qs, urlparse
        url = "https://cn.bing.com/search?q=" + quote("site:v.qq.com/x/cover " + key)
        text = self._fetch_text(url, headers={"Referer": "https://cn.bing.com/"})
        items, seen = [], set()
        pairs = re.findall(r'<h2[^>]*>\s*<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>',
                           text or "", re.S)
        pairs += [(("https://v.qq.com/x/cover/%s.html" % cid), t) for cid, t in re.findall(
            r'href="https://v\.qq\.com/x/cover/(mz[a-z0-9]+)(?:\.html|/[^"]*)"[^>]*>(.*?)</a>',
            text or "", re.S)]
        for href, raw_title in pairs:
            href = href.replace("&amp;", "&")
            real = href
            try:
                u = parse_qs(urlparse(href).query).get("u", [""])[0]
                if u.startswith("a1"):
                    real = base64.urlsafe_b64decode(
                        u[2:] + "=" * (-len(u[2:]) % 4)).decode("utf-8", "ignore")
            except Exception:
                pass
            m = re.search(r"v\.qq\.com/x/cover/(mz[a-z0-9]+)", real)
            if not m:
                continue
            cid = m.group(1)
            name = re.sub(r"[-_].*腾讯视频.*$", "", self._clean(raw_title)).strip()
            if not name or cid in seen:
                continue
            seen.add(cid)
            items.append({"vod_id": self._vod_id(cid, name, ""),
                          "vod_name": name, "vod_pic": "", "vod_remarks": "腾讯视频"})
        return items

    def searchContent(self, key, quick, pg="1"):
        key = (key or "").strip()
        try:
            page = max(1, int(pg))
        except Exception:
            page = 1
        if not key:
            return {"list": [], "page": page, "pagecount": 1, "limit": 30, "total": 0}
        items = self._search_api(key, page)
        if not items and page == 1:
            items = self._search_bing(key)
        return {"list": items, "page": page, "pagecount": page + (1 if items else 0),
                "limit": 30, "total": len(items)}

    # ---------- 详情 / 选集 ----------
    def _episodes_api(self, cid):
        url = ("https://pbaccess.video.qq.com/trpc.universal_backend_service."
               "page_server_rpc.PageServer/GetPageData?video_appid=3000010&vplatform=2")
        body = {
            "page_params": {
                "req_from": "web_vsite", "page_id": "detail_page",
                "page_type": "detail_operation", "cid": cid, "lid": "",
                "page_context": "cid=%s;page_num=0;page_size=100;order=1;" % cid,
            },
            "page_bypass_params": {
                "params": {"caller_id": "3000010", "platform_id": "2",
                           "data_src_1": "", "data_src_2": "", "data_src_3": "",
                           "vplatform_id": "2"},
                "scene": "detail", "abtest_bypass_id": str(uuid.uuid4()),
            },
            "has_cache": 1,
        }
        text = self._fetch_text(url, data=body)
        episodes, seen = [], set()

        def walk(obj):
            if isinstance(obj, dict):
                vid = obj.get("vid") or ""
                title = (obj.get("play_title") or obj.get("episode_title")
                         or obj.get("title") or "")
                if isinstance(vid, str) and re.fullmatch(r"[a-z0-9]{10,20}", vid) \
                        and vid not in seen and isinstance(title, str) and title.strip():
                    seen.add(vid)
                    name = self._clean(title).replace("$", " ").replace("#", " ")
                    episodes.append("%s$%s/x/cover/%s/%s.html" % (name, self.HOST, cid, vid))
                for v in obj.values():
                    walk(v)
            elif isinstance(obj, list):
                for v in obj:
                    walk(v)

        try:
            walk(json.loads(text))
        except Exception:
            pass
        return episodes

    def detailContent(self, ids):
        vod_id = ids[0] if ids else ""
        cid, name, pic = self._parse_vod_id(vod_id)
        episodes = self._episodes_api(cid) if cid else []
        if not episodes:
            episodes = ["正片$%s/x/cover/%s.html" % (self.HOST, cid)]
        return {"list": [{
            "vod_id": vod_id,
            "vod_name": name or "腾讯视频",
            "vod_pic": pic,
            "vod_remarks": "",
            "vod_content": "",
            "vod_play_from": "腾讯视频",
            "vod_play_url": "#".join(episodes),
        }]}

    def playerContent(self, flag, id, vipFlags):
        url = id or self.HOST
        headers = dict(self.HEADERS)
        if self.isVideoFormat(url):
            return {"parse": 0, "jx": 0, "playUrl": "", "url": url, "header": headers}
        # 官方播放页交给壳子嗅探/解析
        return {"parse": 1, "jx": 1, "playUrl": "", "url": url, "header": headers}
