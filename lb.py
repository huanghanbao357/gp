"""
@header({
  searchable: 1,
  filterable: 0,
  quickSearch: 1,
  title: 'spider_LB资源',
  lang: 'hipy',
})
"""

# -*- coding: utf-8 -*-
# LB资源 Python 爬虫（TVBox / hipy 格式，限制级）
# 数据来源：MacCMS provide/vod 接口 https://lbapi9.com/api.php/provide/vod/
#   分类/列表：?ac=list&t={type_id}&pg={page}（响应含 class 分类表）
#   搜索：?ac=list&wd={keyword}&pg={page}
#   详情：?ac=detail&ids={vod_id}（vod_play_url 为「集名$m3u8地址」）
# 安全过滤：type_id 7、14、16 分类不纳入；标题含未成年相关关键词的条目
#           在列表/搜索/详情中一律剔除；搜索词命中关键词直接返回空。
import html as _html
import json
import re
import urllib.request
from urllib.parse import quote

try:
    from base.spider import Spider as BaseSpider
except Exception:
    class BaseSpider(object):
        pass

SITE_NAME = "LB资源"
API = "https://lbapi9.com/api.php/provide/vod/"
UA = ("Mozilla/5.0 (Linux; Android 12) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0 Safari/537.36")
TIMEOUT = 20

BLOCKED_TYPES = {"7", "14", "16"}
BLOCKED_WORDS = ("未成年", "未满十八", "未满18", "18岁以下", "幼女",
                 "萝莉", "loli", "小学生", "初中生", "儿童", "underage")


def _clean(s):
    s = re.sub(r"<[^>]+>", " ", str(s or ""))
    return re.sub(r"\s+", " ", _html.unescape(s)).strip()


def _blocked(item):
    if str(item.get("type_id") or "") in BLOCKED_TYPES:
        return True
    title = str(item.get("vod_name") or "").lower()
    return any(w in title for w in BLOCKED_WORDS)


def _vod(item):
    if not isinstance(item, dict) or _blocked(item):
        return None
    vid = str(item.get("vod_id") or "")
    name = _clean(item.get("vod_name"))
    if not vid or not name:
        return None
    return {
        "vod_id": vid,
        "vod_name": name,
        "vod_pic": str(item.get("vod_pic") or "").replace("\\/", "/"),
        "vod_remarks": _clean(item.get("vod_remarks")),
        "vod_year": str(item.get("vod_year") or ""),
        "type_name": _clean(item.get("type_name")),
    }


class Spider(BaseSpider):

    def getName(self):
        return SITE_NAME

    def init(self, extend=""):
        pass

    # ---------- 网络 ----------
    def _get_json(self, params):
        url = API + "?" + params
        req = urllib.request.Request(url, headers={
            "User-Agent": UA, "Referer": "https://lbapi9.com/"})
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
                return json.loads(resp.read().decode("utf-8", "ignore"))
        except Exception:
            return {}

    def _classes(self, data):
        classes = []
        for c in data.get("class") or []:
            tid = str(c.get("type_id") or "")
            if not tid or tid in BLOCKED_TYPES:
                continue
            classes.append({"type_id": tid,
                            "type_name": _clean(c.get("type_name"))})
        return classes

    def _page_result(self, data, page):
        vods = [v for v in (_vod(r) for r in data.get("list") or []) if v]
        return {
            "page": int(data.get("page") or page),
            "pagecount": int(data.get("pagecount") or page),
            "limit": int(data.get("limit") or 20),
            "total": int(data.get("total") or len(vods)),
            "list": vods,
        }

    # ---------- 首页 / 分类 ----------
    def homeContent(self, filter):
        data = self._get_json("ac=list&pg=1")
        result = {"class": self._classes(data)}
        result["list"] = self._page_result(data, 1)["list"]
        return result

    def categoryContent(self, tid, pg, filter, extend):
        page = max(1, int(pg or 1))
        tid = str(tid or "")
        if tid in BLOCKED_TYPES:
            return {"page": page, "pagecount": page, "limit": 20,
                    "total": 0, "list": []}
        params = "ac=list&pg=%d" % page
        if tid and tid != "0":
            params += "&t=" + quote(tid)
        return self._page_result(self._get_json(params), page)

    # ---------- 详情 ----------
    def detailContent(self, ids):
        vid = str(ids[0] if isinstance(ids, (list, tuple)) else ids or "")
        m = re.search(r"\d+", vid)
        if not m:
            return {"list": []}
        data = self._get_json("ac=detail&ids=" + m.group(0))
        rows = data.get("list") or []
        if not rows or _blocked(rows[0]):
            return {"list": []}
        item = rows[0]
        vod = _vod(item)
        if not vod:
            return {"list": []}
        # vod_play_from / vod_play_url 多线路以 $$$ 分隔，集以 # 分隔
        froms = str(item.get("vod_play_from") or "在线播放").split("$$$")
        urls = str(item.get("vod_play_url") or "").split("$$$")
        play_from, play_url = [], []
        for i, group in enumerate(urls):
            eps = []
            for ep in group.split("#"):
                ep = ep.strip()
                if not ep:
                    continue
                if "$" in ep:
                    name, url = ep.split("$", 1)
                else:
                    name, url = "播放", ep
                if url.startswith("http"):
                    eps.append("%s$%s" % (_clean(name) or "播放", url))
            if eps:
                play_from.append(_clean(froms[i]) if i < len(froms)
                                 and _clean(froms[i]) else "线路%d" % (i + 1))
                play_url.append("#".join(eps))
        vod.update({
            "vod_actor": _clean(item.get("vod_actor")),
            "vod_director": _clean(item.get("vod_director")),
            "vod_content": _clean(item.get("vod_content")
                                  or item.get("vod_blurb")),
            "vod_play_from": "$$$".join(play_from),
            "vod_play_url": "$$$".join(play_url),
        })
        return {"list": [vod]}

    # ---------- 搜索 ----------
    def searchContent(self, key, quick, pg="1"):
        page = max(1, int(pg or 1))
        key = str(key or "").strip()
        if not key or any(w in key.lower() for w in BLOCKED_WORDS):
            return {"page": page, "pagecount": page, "limit": 20,
                    "total": 0, "list": []}
        data = self._get_json("ac=list&pg=%d&wd=%s" % (page, quote(key)))
        return self._page_result(data, page)

    # ---------- 播放 ----------
    def playerContent(self, flag, id, vipFlags):
        url = str(id or "")
        return {"parse": 0, "playUrl": "", "url": url,
                "header": {"User-Agent": UA,
                           "Referer": "https://lbapi9.com/"}}

    def localProxy(self, param):
        return None

    def isVideoFormat(self, url):
        return ".m3u8" in str(url or "") or ".mp4" in str(url or "")

    def manualVideoCheck(self):
        return False
