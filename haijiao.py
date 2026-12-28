# -*- coding: utf-8 -*-
import re
import sys
import json
import gzip
import time
import base64
import threading
import html as _html

try:
    from concurrent.futures import ThreadPoolExecutor
except ImportError:
    ThreadPoolExecutor = None

try:
    from urllib.parse import quote, unquote
    from urllib.request import Request, urlopen
except ImportError:  # Python 2
    from urllib import quote, unquote
    from urllib2 import Request, urlopen

try:
    import ssl
except ImportError:
    ssl = None

try:
    import requests
except ImportError:
    requests = None

try:
    from base.spider import Spider as BaseSpider
except Exception:
    class BaseSpider(object):
        def log(self, msg):
            print(msg)


BASE = "https://haijiaowang.com"
UA = ("Mozilla/5.0 (Linux; Android 13; Pixel 6) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Mobile Safari/537.36")
REFERER = BASE + "/"

# 站点所有图片（pic.tukqxb.cn）均为 AES-128-CBC + PKCS7 加密，前端 image.0821.js 解密后展示
PIC_KEY = b"f5d965df75336270"
PIC_IV = b"97b60394abc2fbe1"
PIC_MAX_URI = 8 * 1024 * 1024
_PIC_CACHE = {}
_PIC_LOCK = threading.Lock()
_JAVA_CIPHER = None
_JAVA_TRIED = False

CATEGORIES = [
    ("c_hjyc", "海角原创", "hjyc"),
    ("c_hjll", "海角乱伦", "hjll"),
    ("c_hjcg", "热门吃瓜", "hjcg"),
    ("c_hjwh", "网黄精品", "hjwh"),
    ("c_hjaidj", "AI短剧", "hjaidj"),
    ("c_lmyq", "绿帽淫妻", "lmyq"),
    ("c_zthj", "主题合集", "zthj"),
    ("c_hjkp", "看片娱乐", "hjkp"),
    ("c_hjth", "探花合集", "hjth"),
    ("c_hjdm", "成人动漫", "hjdm"),
    ("c_hjby", "海角搬运", "hjby"),
    ("c_yczm", "原创招募", "yczm"),
]

ORDERS = [
    ("o_hot", "海角热门", "hot"),
    ("o_today", "今日更新", "today"),
    ("o_new", "最新发布", "new"),
]

SLUG_MAP = dict((slug, tid) for tid, _, slug in CATEGORIES)
ORDER_SET = set(o for _, _, o in ORDERS)

PAGE_SIZE = 20
TAG_LIMIT = 40

RE_TOTAL_LI = re.compile(r'id="total"[^>]*>\s*<a[^>]+href="([^"]+)"', re.S)
RE_PAGE_LI = re.compile(
    r'class="van-pagination__item[^"]*"[^>]*>\s*<a[^>]+href="([^"]+)"', re.S)


def _clean(s):
    if not s:
        return ""
    s = re.sub(r"<script.*?</script>", "", s, flags=re.S | re.I)
    s = re.sub(r"<[^>]+>", "", s)
    s = _html.unescape(s)
    return s.replace("\xa0", " ").replace("`", "").strip()


def _as_text(resp):
    if resp is None:
        return ""
    if isinstance(resp, str):
        return resp
    if isinstance(resp, (bytes, bytearray)):
        if resp[:2] == b"\x1f\x8b":
            try:
                resp = gzip.decompress(resp)
            except Exception:
                pass
        return resp.decode("utf-8", "ignore")
    if isinstance(resp, dict):
        v = resp.get("content") or resp.get("text") or resp.get("data") or ""
        return _as_text(v)
    text = getattr(resp, "text", None)
    if text:
        return text
    content = getattr(resp, "content", None)
    if content is not None:
        return _as_text(content)
    return ""


# ---------- 图片解密（纯 Python AES-128-CBC，无第三方依赖） ----------

def _xtime(a):
    return ((a << 1) ^ 0x1b) & 0xff if a & 0x80 else (a << 1) & 0xff


def _gmul(a, b):
    r = 0
    while b:
        if b & 1:
            r ^= a
        a = _xtime(a)
        b >>= 1
    return r


def _build_aes_tables():
    inv_gf = [0] * 256
    for i in range(1, 256):
        r, base, e = 1, i, 254
        while e:
            if e & 1:
                r = _gmul(r, base)
            base = _gmul(base, base)
            e >>= 1
        inv_gf[i] = r
    sbox = [0] * 256
    inv = [0] * 256
    for i in range(256):
        x = inv_gf[i]
        s = x
        for sh in range(1, 5):
            s ^= ((x << sh) | (x >> (8 - sh))) & 0xff
        s ^= 0x63
        sbox[i] = s
        inv[s] = i
    l0 = [0] * 256
    l1 = [0] * 256
    l2 = [0] * 256
    l3 = [0] * 256
    for x in range(256):
        b9 = _gmul(x, 9)
        b11 = _gmul(x, 11)
        b13 = _gmul(x, 13)
        b14 = _gmul(x, 14)
        l0[x] = (b14 << 24) | (b9 << 16) | (b13 << 8) | b11
        l1[x] = (b11 << 24) | (b14 << 16) | (b9 << 8) | b13
        l2[x] = (b13 << 24) | (b11 << 16) | (b14 << 8) | b9
        l3[x] = (b9 << 24) | (b13 << 16) | (b11 << 8) | b14
    td0 = [l0[inv[x]] for x in range(256)]
    td1 = [l1[inv[x]] for x in range(256)]
    td2 = [l2[inv[x]] for x in range(256)]
    td3 = [l3[inv[x]] for x in range(256)]
    return sbox, inv, td0, td1, td2, td3, l0, l1, l2, l3


_AES_SBOX, _AES_INV_SBOX, _TD0, _TD1, _TD2, _TD3, _L0, _L1, _L2, _L3 = _build_aes_tables()


def _aes_expand_key(key):
    w = [int.from_bytes(key[i:i + 4], "big") for i in range(0, 16, 4)]
    rcon = 1
    for i in range(4, 44):
        temp = w[i - 1]
        if i % 4 == 0:
            temp = ((temp << 8) & 0xffffffff) | (temp >> 24)
            temp = ((_AES_SBOX[(temp >> 24) & 0xff] << 24) |
                    (_AES_SBOX[(temp >> 16) & 0xff] << 16) |
                    (_AES_SBOX[(temp >> 8) & 0xff] << 8) |
                    _AES_SBOX[temp & 0xff])
            temp ^= (rcon << 24)
            rcon = _xtime(rcon)
        w.append(w[i - 4] ^ temp)
    return w


def _aes_inv_mix_word(v):
    return (_L0[(v >> 24) & 0xff] ^ _L1[(v >> 16) & 0xff] ^
            _L2[(v >> 8) & 0xff] ^ _L3[v & 0xff])


def _aes_decrypt_words(c0, c1, c2, c3, w, dw):
    c0 ^= w[40]
    c1 ^= w[41]
    c2 ^= w[42]
    c3 ^= w[43]
    idx = 9
    while idx >= 1:
        base = idx * 4
        n0 = (_TD0[(c0 >> 24) & 0xff] ^ _TD1[(c3 >> 16) & 0xff] ^
              _TD2[(c2 >> 8) & 0xff] ^ _TD3[c1 & 0xff] ^ dw[base])
        n1 = (_TD0[(c1 >> 24) & 0xff] ^ _TD1[(c0 >> 16) & 0xff] ^
              _TD2[(c3 >> 8) & 0xff] ^ _TD3[c2 & 0xff] ^ dw[base + 1])
        n2 = (_TD0[(c2 >> 24) & 0xff] ^ _TD1[(c1 >> 16) & 0xff] ^
              _TD2[(c0 >> 8) & 0xff] ^ _TD3[c3 & 0xff] ^ dw[base + 2])
        n3 = (_TD0[(c3 >> 24) & 0xff] ^ _TD1[(c2 >> 16) & 0xff] ^
              _TD2[(c1 >> 8) & 0xff] ^ _TD3[c0 & 0xff] ^ dw[base + 3])
        c0, c1, c2, c3 = n0, n1, n2, n3
        idx -= 1
    n0 = ((_AES_INV_SBOX[(c0 >> 24) & 0xff] << 24) |
          (_AES_INV_SBOX[(c3 >> 16) & 0xff] << 16) |
          (_AES_INV_SBOX[(c2 >> 8) & 0xff] << 8) |
          _AES_INV_SBOX[c1 & 0xff]) ^ w[0]
    n1 = ((_AES_INV_SBOX[(c1 >> 24) & 0xff] << 24) |
          (_AES_INV_SBOX[(c0 >> 16) & 0xff] << 16) |
          (_AES_INV_SBOX[(c3 >> 8) & 0xff] << 8) |
          _AES_INV_SBOX[c2 & 0xff]) ^ w[1]
    n2 = ((_AES_INV_SBOX[(c2 >> 24) & 0xff] << 24) |
          (_AES_INV_SBOX[(c1 >> 16) & 0xff] << 16) |
          (_AES_INV_SBOX[(c0 >> 8) & 0xff] << 8) |
          _AES_INV_SBOX[c3 & 0xff]) ^ w[2]
    n3 = ((_AES_INV_SBOX[(c3 >> 24) & 0xff] << 24) |
          (_AES_INV_SBOX[(c2 >> 16) & 0xff] << 16) |
          (_AES_INV_SBOX[(c1 >> 8) & 0xff] << 8) |
          _AES_INV_SBOX[c0 & 0xff]) ^ w[3]
    return n0, n1, n2, n3


def _aes128_cbc_decrypt(data, key, iv):
    w = _aes_expand_key(key)
    dw = list(w)
    for rnd in range(1, 10):
        for c in range(4):
            dw[rnd * 4 + c] = _aes_inv_mix_word(w[rnd * 4 + c])
    if len(data) % 16:
        data = data[:len(data) - (len(data) % 16)]
    p0 = int.from_bytes(iv[0:4], "big")
    p1 = int.from_bytes(iv[4:8], "big")
    p2 = int.from_bytes(iv[8:12], "big")
    p3 = int.from_bytes(iv[12:16], "big")
    out = bytearray()
    for i in range(0, len(data), 16):
        b = data[i:i + 16]
        c0 = int.from_bytes(b[0:4], "big")
        c1 = int.from_bytes(b[4:8], "big")
        c2 = int.from_bytes(b[8:12], "big")
        c3 = int.from_bytes(b[12:16], "big")
        d0, d1, d2, d3 = _aes_decrypt_words(c0, c1, c2, c3, w, dw)
        out.extend((d0 ^ p0).to_bytes(4, "big"))
        out.extend((d1 ^ p1).to_bytes(4, "big"))
        out.extend((d2 ^ p2).to_bytes(4, "big"))
        out.extend((d3 ^ p3).to_bytes(4, "big"))
        p0, p1, p2, p3 = c0, c1, c2, c3
    return bytes(out)


def _java_aes_decrypt(data, key, iv):
    global _JAVA_CIPHER, _JAVA_TRIED
    if not _JAVA_TRIED:
        _JAVA_TRIED = True
        try:
            from javax.crypto import Cipher
            from javax.crypto.spec import SecretKeySpec, IvParameterSpec
            _JAVA_CIPHER = (Cipher, SecretKeySpec, IvParameterSpec)
        except Exception:
            _JAVA_CIPHER = None
    if not _JAVA_CIPHER:
        return None
    Cipher, SecretKeySpec, IvParameterSpec = _JAVA_CIPHER
    cipher = Cipher.getInstance("AES/CBC/PKCS5Padding")
    cipher.init(Cipher.DECRYPT_MODE, SecretKeySpec(key, "AES"), IvParameterSpec(iv))
    out = cipher.doFinal(data)
    return bytes(out)


def _decrypt_image(data):
    if not data:
        return None
    if len(data) % 16 == 0:
        try:
            out = _java_aes_decrypt(data, PIC_KEY, PIC_IV)
        except Exception:
            out = None
        if out is None:
            try:
                from Crypto.Cipher import AES as _AES
                out = _AES.new(PIC_KEY, _AES.MODE_CBC, PIC_IV).decrypt(data)
            except Exception:
                out = None
        if out is None:
            try:
                out = _aes128_cbc_decrypt(data, PIC_KEY, PIC_IV)
            except Exception:
                out = None
        if out:
            pad = out[-1] if out else 0
            if 1 <= pad <= 16 and out[-pad:] == bytes([pad]) * pad:
                out = out[:-pad]
            if _image_mime(out):
                return out
    if _image_mime(data):
        return data
    return None


def _image_mime(data):
    if not data:
        return ""
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return ""


class Spider(BaseSpider):

    def __init__(self, *args, **kwargs):
        self.extend = ""
        self._tag_cache = None

    def getName(self):
        return "海角网"

    def init(self, extend=""):
        self.extend = extend or ""
        return

    def isVideoFormat(self, url):
        return bool(url) and (".m3u8" in url or ".mp4" in url)

    def manualVideoCheck(self):
        return False

    # ---------- 基础请求 ----------

    def _headers(self, referer=REFERER):
        return {
            "User-Agent": UA,
            "Referer": referer,
            "Accept-Language": "zh-CN,zh;q=0.9",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        }

    def _get(self, url, referer=REFERER):
        for attempt in range(3):
            text = self._get_once(url, referer)
            if text:
                return text
            if attempt < 2:
                time.sleep(0.5)
        return ""

    def _get_once(self, url, referer=REFERER):
        headers = self._headers(referer)
        fetch = getattr(self, "fetch", None)
        if fetch:
            try:
                text = _as_text(fetch(url, headers=headers, timeout=20))
                if text:
                    return text.replace("\x00", "")
            except Exception as e:
                self.log("fetch fail %s %r" % (url, e))
        if requests is not None:
            try:
                r = requests.get(url, headers=headers, timeout=20, verify=False)
                r.encoding = "utf-8"
                return (r.text or "").replace("\x00", "")
            except Exception as e:
                self.log("requests fail %s %r" % (url, e))
        try:
            req = Request(url, headers=headers)
            ctx = None
            if ssl is not None:
                ctx = ssl.create_default_context()
                ctx.check_hostname = False
                ctx.verify_mode = ssl.CERT_NONE
            r = urlopen(req, timeout=20, context=ctx)
            data = r.read()
            if data[:2] == b"\x1f\x8b":
                data = gzip.decompress(data)
            return data.decode("utf-8", "ignore").replace("\x00", "")
        except Exception as e:
            self.log("urllib fail %s %r" % (url, e))
        return ""

    # ---------- tid 解析 ----------

    @staticmethod
    def _split_tid(tid):
        tid = str(tid or "").strip()
        if tid.startswith("c_") and len(tid) > 2:
            return "c", tid[2:]
        if tid.startswith("t_") and len(tid) > 2:
            return "t", tid[2:]
        if tid.startswith("o_") and len(tid) > 2:
            return "o", tid[2:]
        if tid in ORDER_SET:
            return "o", tid
        if tid in SLUG_MAP:
            return "c", tid
        return "t", tid

    def _list_url(self, tid, pg):
        kind, val = self._split_tid(tid)
        if kind == "o":
            url = "%s/order/%s/" % (BASE, val)
            if pg > 1:
                url += "page/%d/" % pg
            return url
        if kind == "t":
            url = "%s/tag/%s/" % (BASE, quote(val, safe=""))
            if pg > 1:
                url += "%d/" % pg
            return url
        url = "%s/category/%s/" % (BASE, val)
        if pg > 1:
            url += "%d/" % pg
        return url

    # ---------- 图片（加密图 → data URI） ----------

    def _get_bytes(self, url):
        headers = self._headers(BASE + "/")
        if requests is not None:
            try:
                r = requests.get(url, headers=headers, timeout=10, verify=False)
                if r.status_code == 200 and r.content:
                    return r.content
            except Exception as e:
                self.log("img requests fail %s %r" % (url, e))
        try:
            req = Request(url, headers=headers)
            ctx = None
            if ssl is not None:
                ctx = ssl.create_default_context()
                ctx.check_hostname = False
                ctx.verify_mode = ssl.CERT_NONE
            r = urlopen(req, timeout=10, context=ctx)
            data = r.read()
            if data[:2] == b"\x1f\x8b":
                data = gzip.decompress(data)
            return data
        except Exception as e:
            self.log("img urllib fail %s %r" % (url, e))
        return b""

    def _pic_data_uri(self, url):
        url = (url or "").strip()
        if not url:
            return ""
        if url.startswith("data:"):
            return url
        if not url.startswith("http"):
            return ""
        with _PIC_LOCK:
            hit = _PIC_CACHE.get(url)
        if hit is not None:
            return hit
        raw = self._get_bytes(url)
        if not raw:
            return ""
        img = _decrypt_image(raw)
        if not img:
            return ""
        mime = _image_mime(img)
        uri = "data:%s;base64,%s" % (mime, base64.b64encode(img).decode("ascii"))
        if len(uri) > PIC_MAX_URI:
            return ""
        with _PIC_LOCK:
            if len(_PIC_CACHE) >= 80:
                _PIC_CACHE.clear()
            _PIC_CACHE[url] = uri
        return uri

    def _resolve_pics(self, rows):
        urls = []
        for row in rows:
            u = row.get("vod_pic") or ""
            if u and u.startswith("http") and u not in urls:
                urls.append(u)
        if not urls:
            return rows
        mapping = {}
        if ThreadPoolExecutor is not None and len(urls) > 1:
            try:
                with ThreadPoolExecutor(max_workers=12) as pool:
                    for u, d in zip(urls, pool.map(self._pic_data_uri, urls)):
                        mapping[u] = d
            except Exception as e:
                self.log("resolvePics %r" % e)
                mapping = {}
        if not mapping:
            for u in urls:
                mapping[u] = self._pic_data_uri(u)
        for row in rows:
            u = row.get("vod_pic") or ""
            if u in mapping and mapping[u]:
                row["vod_pic"] = mapping[u]
        return rows

    # ---------- 标签（二级子分类） ----------

    def _top_tags(self):
        if self._tag_cache is not None:
            return self._tag_cache
        tags = []
        try:
            html = self._get(BASE + "/tags/")
            for m in re.finditer(
                    r'<a\s+href="/tag/([^/"]+)/"[^>]*>\s*<h3>(.*?)</h3>',
                    html, re.S):
                raw = unquote(m.group(1))
                if raw and raw not in tags:
                    tags.append(raw)
                if len(tags) >= TAG_LIMIT:
                    break
        except Exception as e:
            self.log("topTags %r" % e)
        self._tag_cache = tags
        return tags

    def _filters(self, tid):
        groups = []
        tags = self._top_tags()
        if tags:
            values = [{"n": "全部", "v": ""}]
            for t in tags:
                values.append({"n": t, "v": "t_" + t})
            groups.append({"key": "cat", "name": "标签", "value": values})
        return groups

    # ---------- 列表解析 ----------

    def _parse_items(self, html, limit=0):
        out = []
        seen = set()
        if not html:
            return out
        start = html.find('<div class="xqbj-list">')
        if start < 0:
            return out
        end = html.find('id="van-pagination"', start)
        if end < 0:
            end = html.find('id="van-pagination"')
        if end < 0:
            end = len(html)
        seg = html[start:end]
        for row in re.split(r'<div class="xqbj-list-rows">', seg)[1:]:
            vm = re.search(r'href="/archives/(\d+)/"', row)
            if not vm:
                continue
            vid = vm.group(1)
            if vid in seen:
                continue
            nm = re.search(r"<h3>(.*?)</h3>", row, re.S)
            name = _clean(nm.group(1)) if nm else ""
            pm = re.search(r'z-image-loader-url="`?([^"`]+)`?"', row)
            if not pm:
                pm = re.search(r'<img[^>]+src="([^"]+)"', row)
            pic = _clean(pm.group(1)) if pm else ""
            rm = re.search(r'is-desktop">\s*(.*?)\s*</div>', row, re.S)
            remark = _clean(rm.group(1)) if rm else ""
            if not name:
                tm = re.search(r'<a[^>]+title="([^"]+)"', row)
                name = _clean(tm.group(1)) if tm else ""
            if not name:
                continue
            seen.add(vid)
            out.append({
                "vod_id": vid,
                "vod_name": name,
                "vod_pic": pic,
                "vod_remarks": remark,
            })
            if limit and len(out) >= limit:
                break
        return self._resolve_pics(out)

    @staticmethod
    def _page_count(html, pg):
        nums = [pg]
        i = html.find('id="van-pagination"')
        seg = html[i:i + 8000] if i >= 0 else html[-20000:]
        m = RE_TOTAL_LI.search(seg)
        if m:
            mm = re.search(r'/(\d+)/?$', m.group(1).strip())
            if mm:
                nums.append(int(mm.group(1)))
        for m in RE_PAGE_LI.finditer(seg):
            mm = re.search(r'/(\d+)/?$', m.group(1).strip())
            if mm:
                nums.append(int(mm.group(1)))
        return max(nums)

    # ---------- TVBox 接口 ----------

    def homeContent(self, filter):
        result = {"class": [], "filters": {}, "list": []}
        classes = []
        try:
            for tid, name, _ in CATEGORIES:
                classes.append({"type_id": tid, "type_name": name})
            for tid, name, _ in ORDERS:
                classes.append({"type_id": tid, "type_name": name})
            result["class"] = classes
            filters = self._filters("")
            for tid, _, _ in CATEGORIES + ORDERS:
                result["filters"][tid] = filters
            home = self._get(BASE + "/")
            if home:
                result["list"] = self._parse_items(home, 30)
        except Exception as e:
            self.log("homeContent %r" % e)
        return result

    def homeVideoContent(self):
        try:
            home = self._get(BASE + "/")
            return {"list": self._parse_items(home, 30) if home else []}
        except Exception as e:
            self.log("homeVideoContent %r" % e)
            return {"list": []}

    def categoryContent(self, tid, pg, filter, extend):
        tid = str(tid or "").strip() or "c_hjyc"
        try:
            pg = int(pg)
        except Exception:
            pg = 1
        if pg < 1:
            pg = 1
        ext = extend if isinstance(extend, dict) else {}
        try:
            actual_tid = str(ext.get("cat") or "").strip() or tid
            url = self._list_url(actual_tid, pg)
            html = self._get(url)
            if not html:
                return {"list": [], "page": pg, "pagecount": pg,
                        "limit": PAGE_SIZE, "total": 0}
            rows = self._parse_items(html)
            pagecount = self._page_count(html, pg)
            return {
                "list": rows,
                "page": pg,
                "pagecount": pagecount,
                "limit": PAGE_SIZE,
                "total": PAGE_SIZE * pagecount,
            }
        except Exception as e:
            self.log("categoryContent %r" % e)
            return {"list": [], "page": pg, "pagecount": pg,
                    "limit": PAGE_SIZE, "total": 0}

    @staticmethod
    def _extract_player_url(html):
        url = ""
        m = re.search(r"data-config='([^']+)'", html, re.S)
        if m:
            raw = _html.unescape(m.group(1))
            try:
                cfg = json.loads(raw)
                video = cfg.get("video") or {}
                url = video.get("url") or ""
                if isinstance(url, list):
                    url = url[0] if url else ""
            except Exception:
                um = re.search(r'"url"\s*:\s*"([^"]+)"', raw)
                if um:
                    url = um.group(1)
        if url:
            url = url.replace("\\/", "/").strip()
        if not url:
            fm = re.search(r'(https?:(?:\\/|/)[^"\'\s<>]+?\.m3u8[^"\'\s<>]*)', html)
            if fm:
                url = fm.group(1).replace("\\/", "/")
        if url.startswith("//"):
            url = "https:" + url
        return _html.unescape(url)

    def detailContent(self, ids):
        try:
            raw = ids[0] if isinstance(ids, (list, tuple)) and ids else str(ids or "")
            vm = re.search(r"(\d+)", str(raw))
            if not vm:
                return {"list": []}
            vid = vm.group(1)
            html = self._get("%s/archives/%s/" % (BASE, vid), referer=REFERER)
            if not html:
                return {"list": []}

            nm = re.search(r'<h1 class="novel-title">(.*?)</h1>', html, re.S)
            name = _clean(nm.group(1)) if nm else ""
            if not name:
                tm = re.search(r"<title>(.*?)(?:\s*\|[^<]*)?</title>", html, re.S)
                name = _clean(tm.group(1)) if tm else ""

            desc = ""
            dm = re.search(r'<meta\s+name="description"\s+content="([^"]*)"', html)
            if dm:
                desc = _clean(dm.group(1))
            if not desc:
                dm = re.search(r'<meta\s+property="og:description"\s+content="([^"]*)"', html)
                if dm:
                    desc = _clean(dm.group(1))

            year = ""
            ym = re.search(r'<meta\s+property="article:published_time"\s+'
                           r'content="(\d{4})-', html)
            if not ym:
                ym = re.search(r'(\d{4})-\d{2}-\d{2}\s*\d{2}:\d{2}', html)
            if ym:
                year = ym.group(1)
            if not year:
                ym = re.search(r"(\d{4})-\d{2}-\d{2}", html)
                year = ym.group(1) if ym else ""

            actor = ""
            am = re.search(r'<div class="novel-info">.*?<h2>(.*?)</h2>', html, re.S)
            if am:
                actor = _clean(am.group(1))

            area = ""
            cm = re.search(r'<div class="detail-info-desc">(.*?)</div>', html, re.S)
            if cm:
                cat = re.search(r'href="/category/[^"]+"[^>]*>\s*<span>(.*?)</span>', cm.group(1), re.S)
                if cat:
                    area = _clean(cat.group(1))

            pic_url = ""
            wrap_at = html.find('<div class="text-wrap">')
            scope = html[wrap_at:] if wrap_at >= 0 else html
            pm = re.search(r'z-image-loader-url="`?([^"`]+)`?"', scope)
            if not pm:
                pm = re.search(r'<img[^>]+src="(https?://[^"]+)"', scope)
            if pm:
                pic_url = _clean(pm.group(1))
            if not pic_url:
                pm = re.search(r'z-image-loader-url="`?([^"`]+)`?"', html)
                if pm:
                    pic_url = _clean(pm.group(1))
            pic = self._pic_data_uri(pic_url) if pic_url else ""

            play_url = self._extract_player_url(html)
            episodes = "正片$%s" % play_url if play_url else ""
            remark = ""
            if cm:
                dt = re.search(r"(\d{4}-\d{2}-\d{2})", cm.group(1))
                if dt:
                    remark = dt.group(1)

            vod = {
                "vod_id": vid,
                "vod_name": name,
                "vod_pic": pic,
                "vod_year": year,
                "vod_area": area,
                "vod_remarks": remark,
                "vod_actor": actor,
                "vod_director": "",
                "vod_content": desc,
                "vod_play_from": "海角网" if episodes else "",
                "vod_play_url": episodes,
            }
            return {"list": [vod]}
        except Exception as e:
            self.log("detailContent %r" % e)
            return {"list": []}

    def playerContent(self, flag, id, vipFlags=None):
        try:
            raw = str(id or "").strip()
            if "$" in raw:
                raw = raw.split("$")[-1]
            url = raw
            play_page = BASE + "/"
            if not raw.startswith("http"):
                if raw.startswith("/"):
                    play_page = BASE + raw
                else:
                    vm = re.search(r"(\d+)", raw)
                    if not vm:
                        return {"parse": 0, "playUrl": "", "url": "", "header": ""}
                    play_page = "%s/archives/%s/" % (BASE, vm.group(1))
                html = self._get(play_page, referer=REFERER)
                url = self._extract_player_url(html) if html else ""
            header = {"User-Agent": UA, "Referer": BASE + "/"}
            return {
                "parse": 0,
                "playUrl": "",
                "url": url,
                "header": header,
            }
        except Exception as e:
            self.log("playerContent %r" % e)
            return {"parse": 0, "playUrl": "", "url": "", "header": ""}


# ---------- 自检 ----------

def _selftest():
    sp = Spider()
    sp.init("")
    ok = True

    def report(name, cond, info=""):
        nonlocal ok
        print("%s %s %s" % ("OK  " if cond else "FAIL", name, info))
        if not cond:
            ok = False

    try:
        home = sp.homeContent(True)
        classes = home.get("class") or []
        filters = home.get("filters") or {}
        report("homeContent", len(classes) >= 12 and len(filters) >= 12,
               "class=%d filters=%d list=%d" % (
                   len(classes), len(filters), len(home.get("list") or [])))
        if not classes:
            raise SystemExit(1)

        cat_tid = classes[0]["type_id"]
        f_groups = filters.get(cat_tid) or []
        report("homeContent filters", len(f_groups) >= 1 and
               len(f_groups[0].get("value") or []) > 1,
               "tid=%s groups=%s" % (
                   cat_tid, ",".join(g.get("name", "") for g in f_groups)))
        tags = [v["v"] for v in (f_groups[0].get("value") or []) if v.get("v")]
        report("homeContent tag options", len(tags) >= 1,
               "tag sample=%s" % (tags[:3],))

        hv = sp.homeVideoContent()
        report("homeVideoContent", len(hv.get("list") or []) > 0,
               "items=%d" % len(hv.get("list") or []))

        cat = sp.categoryContent(cat_tid, 1, True, {})
        rows = cat.get("list") or []
        pic_ok = bool(rows) and (rows[0].get("vod_pic") or "").startswith("data:image/")
        report("categoryContent", len(rows) > 0 and cat.get("pagecount", 1) >= 1 and pic_ok,
               "tid=%s items=%d pagecount=%s pic=%s first=%s" % (
                   cat_tid, len(rows), cat.get("pagecount"), pic_ok,
                   rows[0].get("vod_name", "")[:20] if rows else "-"))

        if rows:
            pg2 = sp.categoryContent(cat_tid, 2, True, {})
            r2 = pg2.get("list") or []
            report("categoryContent page2", len(r2) > 0 and
                   (r2[0]["vod_id"] != rows[0]["vod_id"]),
                   "items=%d first=%s" % (
                       len(r2), r2[0]["vod_id"] if r2 else "-"))

        if tags:
            sub = sp.categoryContent(cat_tid, 1, True, {"cat": tags[0]})
            srows = sub.get("list") or []
            report("categoryContent sub tag", len(srows) > 0,
                   "tag=%s items=%d first=%s" % (
                       tags[0], len(srows),
                       srows[0].get("vod_name", "")[:20] if srows else "-"))

        order_tid = None
        for c in classes:
            if c["type_id"].startswith("o_"):
                order_tid = c["type_id"]
                break
        if order_tid:
            od = sp.categoryContent(order_tid, 1, True, {})
            orows = od.get("list") or []
            report("categoryContent order", len(orows) > 0,
                   "tid=%s items=%d first=%s" % (
                       order_tid, len(orows),
                       orows[0].get("vod_name", "")[:20] if orows else "-"))

        vod_id = rows[0]["vod_id"] if rows else ""
        det = sp.detailContent([vod_id])
        v = (det.get("list") or [None])[0] or {}
        play_groups = [x for x in (v.get("vod_play_url") or "").split("$$$") if x]
        plays = play_groups[0].split("#") if play_groups else []
        pic_uri = v.get("vod_pic") or ""
        report("detailContent",
               bool(v.get("vod_name")) and len(plays) > 0 and
               pic_uri.startswith("data:image/"),
               "id=%s name=%s pic=%s year=%s area=%s actor=%s dir=%s desc=%d plays=%d" % (
                   vod_id, (v.get("vod_name") or "")[:25], pic_uri[:22],
                   v.get("vod_year"), v.get("vod_area"),
                   (v.get("vod_actor") or "")[:15],
                   v.get("vod_director"), len(v.get("vod_content") or ""),
                   len(plays)))

        if plays:
            purl = plays[0].split("$", 1)[1]
            play = sp.playerContent(v.get("vod_play_from") or "", purl, None)
            url = play.get("url") or ""
            report("playerContent", url.startswith("http"),
                   "url=%s header=%s" % (url[:80], bool(play.get("header"))))
        else:
            report("playerContent", False, "no play url")
    except Exception as e:
        print("FAIL exception %r" % (e,))
        ok = False

    print("SELFTEST", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.exit(_selftest())
