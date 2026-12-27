# -*- coding: utf-8 -*-
import base64
import json
import re
import uuid
from urllib.parse import quote, unquote, urlparse, parse_qsl, urlencode

import requests

try:
    from base.spider import Spider as BaseSpider
except Exception:
    class BaseSpider(object):
        def getProxyUrl(self):
            return "http://127.0.0.1/proxy?do=py"


class Spider(BaseSpider):
    def __init__(self):
        self.host = "https://nvg.nvg221u.com"
        self.channel = "vvsp"
        self.api_bases = [
            "https://apissss.xn--d9u11dw2l41at78afwi.xn--fiqs8s",
            "https://4sw.4swzley.com:52000",
            "https://ez2.ez2isk1.com:52000",
            "https://pt2.pt2nitg.com:52000",
            "https://wnt.wntyvja.com:25118",
            "https://xk4.xk4b9pa.com:25118",
            "https://d9o.d9orrn5.com:25118",
        ]
        self.pic_hosts = [
            "https://ww988.sseyy2.uno",
            "https://mnbbcs2.xn--ur0as39bpwc.cn",
        ]
        self.img_key = b"H0Z%7n#k$H8*M7xSE^N@8xXZPG*RZ&wY"
        self.headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                          "AppleWebKit/537.36 (KHTML, like Gecko) "
                          "Chrome/124.0 Safari/537.36",
            "Referer": self.host + "/video",
            "Origin": self.host,
            "Accept": "application/json",
        }
        self.session = requests.Session()
        self.token = ""
        self.fingerprint = str(uuid.uuid4())
        self.cdn_lines = None
        self.bootstrapped = False

    def getName(self):
        return "Vv视频"

    def init(self, extend=""):
        cfg = {}
        if isinstance(extend, dict):
            cfg = extend
        elif isinstance(extend, str) and extend.strip():
            text = extend.strip()
            if text.startswith("http"):
                cfg = {"host": text}
            else:
                try:
                    cfg = json.loads(text)
                except Exception:
                    cfg = {}
        if cfg.get("host"):
            self.host = str(cfg["host"]).rstrip("/")
            self.headers["Referer"] = self.host + "/video"
            self.headers["Origin"] = self.host
        if cfg.get("channel"):
            self.channel = str(cfg["channel"])
        bases = cfg.get("api_bases") or cfg.get("api_base")
        if isinstance(bases, str):
            bases = [bases]
        if isinstance(bases, list) and bases:
            self.api_bases = [str(b).rstrip("/") for b in bases]
        return None

    @staticmethod
    def _decrypt(obj):
        if isinstance(obj, dict) and isinstance(obj.get("key"), str) \
                and isinstance(obj.get("data"), str) and obj["key"]:
            raw = base64.urlsafe_b64decode(
                obj["data"] + "=" * (-len(obj["data"]) % 4))
            kb = obj["key"].encode()
            plain = bytes(b ^ kb[i % len(kb)] for i, b in enumerate(raw))
            try:
                data = json.loads(plain.decode("utf-8"))
            except Exception:
                data = plain.decode("utf-8", "ignore")
            if "code" in obj:
                out = dict(obj)
                out["data"] = Spider._decrypt(data)
                return out
            return Spider._decrypt(data)
        if isinstance(obj, dict):
            return {k: Spider._decrypt(v) for k, v in obj.items()}
        if isinstance(obj, list):
            return [Spider._decrypt(x) for x in obj]
        return obj

    @staticmethod
    def _fnv(text):
        h = 2166136261
        for ch in text:
            h = ((h ^ ord(ch)) * 16777619) & 0xFFFFFFFF
        return format(h, "08x")

    def _bootstrap(self):
        if self.bootstrapped:
            return
        self.bootstrapped = True
        try:
            r = self.session.get(self.host + "/video",
                                 headers=self.headers, timeout=20)
            html = r.text
            cfg = None
            for m in re.finditer(r'\["([A-Za-z0-9+/=]{50,})","([^"]+)"\]', html):
                raw = base64.b64decode(m.group(1))
                key = m.group(2).encode()
                try:
                    table = json.loads(bytes(
                        b ^ key[i % len(key)] for i, b in enumerate(raw)))
                except Exception:
                    continue
                if isinstance(table, list) and table and \
                        isinstance(table[0], dict) and "token" in table[0]:
                    cfg = table[0]
                    break
            if cfg:
                payload = json.loads(base64.urlsafe_b64decode(
                    cfg["token"].split(".")[0] + "=="))
                proof = -1
                for i in range(int(payload.get("maxIterations", 2000000))):
                    if self._fnv("%s|%d" % (payload["seed"], i))[
                            :payload["difficulty"]] == "0" * payload["difficulty"]:
                        proof = i
                        break
                meta = {"ua": self.headers["User-Agent"], "lang": "zh-CN",
                        "tz": "Asia/Shanghai", "screen": "1920x1080",
                        "webdriver": False, "framed": False}
                body = {"token": cfg["token"], "proof": proof, "meta": meta,
                        "path": cfg["returnPath"],
                        "key": self._fnv("|".join([
                            cfg["token"], meta["ua"], meta["lang"], meta["tz"],
                            meta["screen"], str(proof)]))}
                r = self.session.post(
                    self.host + cfg["returnPath"],
                    data={"__viewChallenge": json.dumps(body)},
                    headers=self.headers, timeout=30)
                html = r.text
            m = re.search(r'atob\("([A-Za-z0-9+/=]+)"\).*?'
                          r'TextEncoder\(\)\.encode\("([^"]+)"\)', html, re.S)
            if m:
                raw = base64.b64decode(m.group(1))
                key = m.group(2).encode()
                urls = json.loads(bytes(
                    b ^ key[i % len(key)] for i, b in enumerate(raw)))
                if isinstance(urls, list) and urls:
                    self.api_bases = [str(u).rstrip("/") for u in urls]
        except Exception:
            pass

    def _request(self, method, path, params=None, body=None, auth=False):
        last = None
        for attempt in range(2):
            for base in list(self.api_bases):
                headers = dict(self.headers)
                if auth and self.token:
                    headers["Authorization"] = "Bearer " + self.token
                try:
                    r = self.session.request(
                        method, base + path,
                        params=dict(params or {}, channel=self.channel),
                        json=body, headers=headers, timeout=20)
                    data = self._decrypt(r.json())
                    if isinstance(data, dict) and data.get("code") == 401 \
                            and auth and attempt == 0:
                        self.token = ""
                        self._login()
                        last = data
                        break
                    if base != self.api_bases[0]:
                        self.api_bases.remove(base)
                        self.api_bases.insert(0, base)
                    if isinstance(data, dict):
                        return data.get("data")
                    return data
                except Exception as e:
                    last = e
                    continue
            if attempt == 0:
                self._bootstrap()
        if isinstance(last, dict):
            return last.get("data")
        return None

    def _login(self):
        if self.token:
            return self.token
        data = self._request(
            "POST", "/api-user/v2/login/fingerprint",
            body={"channel": self.channel, "fingerPrint": self.fingerprint})
        if isinstance(data, dict):
            self.token = str(data.get("accessToken") or "")
        return self.token

    def _api(self, path, params=None, auth=False):
        if auth:
            self._login()
        return self._request("GET", path, params=params, auth=auth)

    def _lines(self):
        if self.cdn_lines is None:
            data = self._api("/api/v2/home/public/cdn/index")
            lines = []
            for row in (data or {}).get("list") or []:
                if isinstance(row, dict) and row.get("id"):
                    lines.append(row)
                    for field in ("picUrl", "picVideoUrl"):
                        host = str(row.get(field) or "").rstrip("/")
                        if host and host not in self.pic_hosts:
                            self.pic_hosts.append(host)
            self.cdn_lines = lines or [
                {"id": 22, "title": "线路1（Vv）"},
                {"id": 24, "title": "线路3（Vv）"},
            ]
        return self.cdn_lines

    def _pic(self, thumb):
        text = str(thumb or "").strip()
        if not text:
            return ""
        if text.startswith("http"):
            path = urlparse(text).path
            marker = "/encryption-ts"
            if marker in path:
                text = path.split(marker, 1)[1]
            else:
                return text
        try:
            proxy = self.getProxyUrl()
        except Exception:
            proxy = ""
        if not proxy:
            return self.pic_hosts[0] + "/encryption-ts" + text
        encoded = base64.urlsafe_b64encode(text.encode()).decode()
        sep = "&" if "?" in proxy else "?"
        return "%s%surl=%s&type=img" % (proxy, sep, quote(encoded, safe=""))

    def _vod(self, item):
        if not isinstance(item, dict) or not item.get("id"):
            return None
        remarks = []
        if item.get("viewCount") is not None:
            remarks.append("%s次观看" % item["viewCount"])
        if item.get("point"):
            remarks.append(str(item["point"]))
        return {
            "vod_id": str(item["id"]),
            "vod_name": str(item.get("title") or ""),
            "vod_pic": self._pic(item.get("thumb")),
            "vod_remarks": " ".join(remarks),
        }

    def _list_result(self, data, pg):
        data = data if isinstance(data, dict) else {}
        rows = data.get("list") or []
        total = int(data.get("total") or len(rows))
        vods = [v for v in (self._vod(r) for r in rows) if v]
        return {"page": pg, "pagecount": max((total + 19) // 20, 1),
                "limit": 20, "total": total, "list": vods}

    def homeContent(self, filter=False):
        classes = [
            {"type_id": "last:0", "type_name": "最新视频"},
            {"type_id": "good:0", "type_name": "每日精选"},
        ]
        data = self._api("/api/v2/home/public/nav/list",
                         {"cate": "video_long"})
        for row in (data or {}).get("list") or []:
            if not isinstance(row, dict):
                continue
            typ = str(row.get("type") or "")
            if typ in ("home", "series") or not row.get("title"):
                continue
            classes.append({
                "type_id": "%s:%s" % (typ, row.get("tid") or 0),
                "type_name": str(row["title"]),
            })
        return {"class": classes, "filters": {}}

    def homeVideoContent(self):
        data = self._api("/api/v2/home/public/video/list",
                         {"page": 1, "limit": 20, "type": "good",
                          "typeId": 0, "videoType": "long"})
        return {"list": self._list_result(data, 1)["list"]}

    def categoryContent(self, tid, pg, filter=False, extend=None):
        try:
            pg = max(int(pg), 1)
        except Exception:
            pg = 1
        typ, _, type_id = str(tid or "last:0").partition(":")
        data = self._api("/api/v2/home/public/video/list",
                         {"page": pg, "limit": 20, "type": typ or "last",
                          "typeId": type_id or 0, "videoType": "long"})
        return self._list_result(data, pg)

    def detailContent(self, ids):
        vid = str(ids[0] if isinstance(ids, (list, tuple)) and ids else ids or "")
        data = self._api("/api/v2/home/public/video/long/detail",
                         {"id": vid}) or {}
        vod = self._vod(data) or {"vod_id": vid, "vod_name": "",
                                  "vod_pic": "", "vod_remarks": ""}
        vod["vod_class"] = str(data.get("classifyTitles") or "")
        vod["vod_tag"] = str(data.get("labelTitles") or "")
        vod["vod_actor"] = str(data.get("actor") or "")
        vod["vod_director"] = str(data.get("author") or "")
        vod["vod_content"] = str(data.get("content") or "")
        vod["vod_year"] = str(data.get("createdAt") or "")[:4]
        lines = self._lines()
        vod["vod_play_from"] = "$$$".join(
            str(x.get("title") or "线路") for x in lines)
        vod["vod_play_url"] = "$$$".join(
            "正片$%s@%s" % (vid, x["id"]) for x in lines)
        return {"list": [vod]}

    def searchContent(self, key, quick=False, pg=1):
        try:
            pg = max(int(pg), 1)
        except Exception:
            pg = 1
        data = self._api("/api/v2/home/public/video/search",
                         {"page": pg, "limit": 20, "keyword": key,
                          "videoType": "long"})
        return self._list_result(data, pg)

    def playerContent(self, flag, id, vipFlags=None):
        vid, _, cdn_id = str(id or "").partition("@")
        data = self._api("/api/v2/home/user/video/play/url",
                         {"id": vid}, auth=True) or {}
        url = str(data.get("masterUrl") or data.get("p720Url")
                  or data.get("p480Url") or "")
        if not url:
            return {"parse": 1, "url": "%s/video/detail/%s" % (self.host, vid),
                    "header": self.headers}
        if cdn_id:
            parsed = urlparse(url)
            query = dict(parse_qsl(parsed.query))
            query["cdnId"] = cdn_id
            url = parsed._replace(query=urlencode(query)).geturl()
        if url.startswith("/"):
            url = self.api_bases[0] + url
        return {"parse": 0, "url": url, "header": self.headers}

    def localProxy(self, param):
        try:
            if isinstance(param, dict):
                if param.get("type") not in (None, "img"):
                    return [404, "text/plain", "", {}]
                encoded = str(param.get("url") or "")
            else:
                encoded = str(param or "")
            path = base64.urlsafe_b64decode(
                unquote(encoded) + "=" * (-len(unquote(encoded)) % 4)
            ).decode()
            content = b""
            for host in self.pic_hosts:
                try:
                    r = self.session.get(host + "/encryption-ts" + path,
                                         headers=self.headers, timeout=15)
                    if r.ok and len(r.content) > 16:
                        content = r.content
                        break
                except Exception:
                    continue
            if not content:
                return [404, "text/plain", "", {}]
            if content[:3] == b"\xff\xd8\xff":
                return [200, "image/jpeg", content, {}]
            from Crypto.Cipher import AES
            plain = AES.new(self.img_key, AES.MODE_CBC,
                            content[:16]).decrypt(content[16:])
            pad = plain[-1]
            if 0 < pad <= 16:
                plain = plain[:-pad]
            ctype = "image/jpeg"
            if plain[:8] == b"\x89PNG\r\n\x1a\n":
                ctype = "image/png"
            elif plain[:4] == b"GIF8":
                ctype = "image/gif"
            elif plain[:4] == b"RIFF" and plain[8:12] == b"WEBP":
                ctype = "image/webp"
            return [200, ctype, plain, {}]
        except Exception:
            return [404, "text/plain", "", {}]

    def isVideoFormat(self, url):
        return ".m3u8" in str(url or "").lower()

    def manualVideoCheck(self):
        return False
