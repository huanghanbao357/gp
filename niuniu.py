# -*- coding: utf-8 -*-
"""TVBox Python 爬虫 - 牛牛视频（由 niuniu-1.1.0.zip / main.js 转换）"""

import base64
import gzip
import hashlib
import json
import os
import re
import struct
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

try:
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
except Exception:
    BaseHTTPRequestHandler = None
    ThreadingHTTPServer = None

try:
    import requests
    _HAS_REQUESTS = True
except Exception:
    _HAS_REQUESTS = False

try:
    from Crypto.Cipher import AES as _AES_MOD
    _HAS_CRYPTO = True
except Exception:
    _HAS_CRYPTO = False

# OK影视 / FongMi TV 的 Python 爬虫运行时会注入 base.spider 模块，
# 加载器要求模块导出的 Spider 必须是 base.spider.Spider 的子类。
try:
    from base.spider import Spider as _BaseSpider
except Exception:
    class _BaseSpider(object):
        def __init__(self):
            self.extend = ""

        def proxyUrl(self, params=None, local=True):
            return ""


BASE_URL = "https://nn.123xiangshang.com:35620"
TAG_PREFIX = "tag:"
PAGE_SIZE = 12
DETAIL_TTL_MS = 5 * 60 * 1000
MAX_BODY_BYTES = 4 * 1024 * 1024
REQUEST_TIMEOUT_MS = 15000
MAX_COVER_BYTES = 8 * 1024 * 1024
COVER_RULES_TTL = 30 * 60
COVER_CACHE_MAX = 64

CATEGORY_DEFS = [
    {"id": "1", "name": "电影"},
    {"id": "2", "name": "剧集"},
    {"id": "3", "name": "综艺"},
    {"id": "4", "name": "动漫"},
    {"id": "5", "name": "短剧"},
    {"id": "11", "name": "直播"},
    {"id": "10", "name": "热舞"},
    {"id": "7", "name": "传媒"},
    {"id": "8", "name": "吃瓜"},
    {"id": "6", "name": "福利"},
    {"id": "9", "name": "午夜"},
    {"id": "12", "name": "AI短剧"},
    {"id": "13", "name": "滴滴"},
    {"id": "14", "name": "嗒嗒"},
]
_CATEGORY_ID_SET = set(c["id"] for c in CATEGORY_DEFS)

LINE_NAMES = {
    "bfzy": "暴风资源", "tkzy": "天空资源", "lzzy": "量子资源", "kkzy": "豪华资源",
    "ffzy": "菲菲资源", "jszy": "极速资源", "jyzy": "金鹰资源", "snzy": "索尼资源",
    "xj": "香蕉资源", "91gc": "午夜资源", "thzy": "传媒资源", "meiju": "热舞资源",
    "djzy": "牛牛短剧", "paopao": "AI短剧", "madou": "牛牛吃瓜", "nnzy10": "牛牛吃瓜",
    "leidian": "滴滴资源", "dle": "牛牛视频", "zbjx": "牛牛直播",
    "shizi": "狮子资源", "newxc": "牛牛资源", "juzi": "橘子资源",
    "xm3u8": "小米资源", "nnzy9": "黄果短剧",
}

PARSER_DEFS = {
    "xj": {"base": "http://82.156.24.206:12345", "path": "/jx/xj22.php?id="},
    "91gc": {"base": "http://91.110.167.179:6100", "path": "/jx/wy.php?id="},
    "thzy": {"base": "http://91.110.167.179:856", "path": "/jx/thz.php?id="},
    "meiju": {"base": "http://82.156.24.206:12345", "path": "/jx/jxm.php?url="},
    "djzy": {"base": "http://82.156.24.206:12345", "path": "/jx/dj.php?url="},
    "paopao": {"base": "http://116.211.150.40:856", "path": "/duanju/dj.php?id="},
    "nnzy9": {"base": "http://116.211.150.40:856", "path": "/duanju/dj.php?id="},
    "madou": {"base": "http://116.211.150.40:5231", "path": "/cg/jx.php?id="},
    "nnzy10": {"base": "http://116.211.150.40:5231", "path": "/cg/jx.php?id="},
    "leidian": {"base": "http://91.110.167.178:199", "path": "/mg/jx.php?id="},
    "dle": {"base": "http://91.110.167.179:856", "path": "/jx/dlejx.php?id="},
    "zbjx": {"base": "http://192.144.141.22", "path": "/jx/migu.php?id="},
    "shizi": {"base": "http://82.156.24.206:12345", "path": "/jx/xj22.php?id="},
}

# 部分线路域名已失效（DNS 不解析或无法连通），播放时自动切换到已验证可用的镜像域名。
# 仅替换主机，保留原路径与查询参数，不影响线路标识与分集选择。
HOST_FALLBACKS = {
    "fengbao12.com": ["bfeng10.com", "v.fengbao14.com", "v.fengbao15.com", "baofeng12.com"],
    "hd.ijycnd.com": ["hd.kuktxu.com"],
    "vip.dytt-tvs.com": ["svip.dyttplay1.com"],
}


def fix_play_host(url):
    text = clean_text(url)
    if not re.match(r"^https?://", text, re.I):
        return url
    try:
        parts = urllib.parse.urlsplit(text)
    except Exception:
        return url
    host = (parts.hostname or "").lower()
    mirrors = HOST_FALLBACKS.get(host)
    if not mirrors:
        return url
    netloc = mirrors[0]
    if parts.port:
        netloc += ":" + str(parts.port)
    return urllib.parse.urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))


# ---------------- AES-128-ECB 解密（纯 Python 兜底） ----------------

def _gmul(a, b):
    p = 0
    for _ in range(8):
        if b & 1:
            p ^= a
        hi = a & 0x80
        a = (a << 1) & 0xff
        if hi:
            a ^= 0x1b
        b >>= 1
    return p & 0xff


def _gf_pow(a, n):
    r = 1
    while n:
        if n & 1:
            r = _gmul(r, a)
        a = _gmul(a, a)
        n >>= 1
    return r


def _rotl8(x, n):
    return ((x << n) | (x >> (8 - n))) & 0xff


def _build_sbox():
    sbox = [0] * 256
    for i in range(256):
        inv = 0 if i == 0 else _gf_pow(i, 254)
        sbox[i] = (inv ^ _rotl8(inv, 1) ^ _rotl8(inv, 2) ^ _rotl8(inv, 3) ^ _rotl8(inv, 4) ^ 0x63) & 0xff
    inv_sbox = [0] * 256
    for i, v in enumerate(sbox):
        inv_sbox[v] = i
    return sbox, inv_sbox


_SBOX, _INV_SBOX = _build_sbox()
_RCON = [0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x80, 0x1b, 0x36]


def _key_expand_128(key):
    w = [list(key[i * 4:i * 4 + 4]) for i in range(4)]
    for i in range(4, 44):
        temp = list(w[i - 1])
        if i % 4 == 0:
            temp = temp[1:] + temp[:1]
            temp = [_SBOX[b] for b in temp]
            temp[0] ^= _RCON[i // 4 - 1]
        w.append([w[i - 4][j] ^ temp[j] for j in range(4)])
    return w


def _inv_shift_rows(state):
    out = [0] * 16
    for r in range(4):
        for c in range(4):
            out[4 * c + r] = state[4 * ((c - r) % 4) + r]
    return out


def _inv_mix_columns(state):
    out = list(state)
    for c in range(4):
        i = 4 * c
        a0, a1, a2, a3 = state[i], state[i + 1], state[i + 2], state[i + 3]
        out[i] = _gmul(a0, 14) ^ _gmul(a1, 11) ^ _gmul(a2, 13) ^ _gmul(a3, 9)
        out[i + 1] = _gmul(a0, 9) ^ _gmul(a1, 14) ^ _gmul(a2, 11) ^ _gmul(a3, 13)
        out[i + 2] = _gmul(a0, 13) ^ _gmul(a1, 9) ^ _gmul(a2, 14) ^ _gmul(a3, 11)
        out[i + 3] = _gmul(a0, 11) ^ _gmul(a1, 13) ^ _gmul(a2, 9) ^ _gmul(a3, 14)
    return out


def _add_round_key(state, w, rnd):
    out = [0] * 16
    for c in range(4):
        for r in range(4):
            out[4 * c + r] = state[4 * c + r] ^ w[rnd * 4 + c][r]
    return out


def _aes128_decrypt_block(block, w):
    state = list(block)
    state = _add_round_key(state, w, 10)
    for rnd in range(9, 0, -1):
        state = _inv_shift_rows(state)
        state = [_INV_SBOX[b] for b in state]
        state = _add_round_key(state, w, rnd)
        state = _inv_mix_columns(state)
    state = _inv_shift_rows(state)
    state = [_INV_SBOX[b] for b in state]
    state = _add_round_key(state, w, 0)
    return bytes(state)


def _aes128_ecb_decrypt_py(key, data):
    w = _key_expand_128(key)
    out = bytearray()
    for off in range(0, len(data), 16):
        out.extend(_aes128_decrypt_block(data[off:off + 16], w))
    return bytes(out)


def _aes128_ecb_decrypt(key, data):
    if _HAS_CRYPTO:
        return _AES_MOD.new(key, _AES_MOD.MODE_ECB).decrypt(data)
    return _aes128_ecb_decrypt_py(key, data)


# ---------------- 文本 / 编解码 ----------------

def clean_text(value):
    if isinstance(value, bool):
        return ""
    if isinstance(value, (int, float)):
        return str(value)
    if not isinstance(value, str):
        return ""
    return re.sub(r"\s+", " ", value).strip()


def encode_value(value):
    return urllib.parse.quote(str(value), safe="-_.!~*'()")


def build_query(params):
    return "&".join(encode_value(p[0]) + "=" + encode_value(p[1]) for p in params)


def pkcs7_unpad(plain):
    if len(plain) == 0 or len(plain) % 16 != 0:
        return None
    pad = plain[-1]
    if pad < 1 or pad > 16:
        return None
    if any(b != pad for b in plain[-pad:]):
        return None
    return plain[:-pad]


def decode_ecb(key_text, ciphertext):
    if len(ciphertext) < 16 or len(ciphertext) % 16 != 0:
        raise Exception("牛牛视频接口数据长度无效")
    key = key_text.encode("utf-8")[:16]
    plain = _aes128_ecb_decrypt(key, ciphertext)
    unpadded = pkcs7_unpad(plain)
    if unpadded is None:
        raise Exception("牛牛视频接口数据解码失败")
    return unpadded.decode("utf-8", "replace")


def decode_body(relative, body):
    text = (body or "").strip()
    if text == "":
        raise Exception("牛牛视频接口返回空数据")
    if text[0] in "{[" :
        return text
    key_text = relative[:16].ljust(16, "0")
    try:
        ciphertext = base64.b64decode(text)
    except Exception:
        raise Exception("牛牛视频接口返回了无法识别的内容")
    return decode_ecb(key_text, ciphertext)


# ---------------- 网络 ----------------

def _decode_http_body(raw, encoding):
    data = raw[:MAX_BODY_BYTES]
    low = (encoding or "").lower()
    if "gzip" in low or data[:2] == b"\x1f\x8b":
        try:
            data = gzip.decompress(data)
        except Exception:
            pass
    return data.decode("utf-8", "replace")


def http_get(url, headers=None):
    hdrs = dict(headers or {})
    if _HAS_REQUESTS:
        resp = requests.get(url, headers=hdrs, timeout=REQUEST_TIMEOUT_MS / 1000.0, allow_redirects=True)
        raw = resp.content[:MAX_BODY_BYTES]
        return resp.status_code, raw.decode("utf-8", "replace")
    req = urllib.request.Request(url, headers=hdrs)
    try:
        with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT_MS / 1000.0) as resp:
            raw = resp.read(MAX_BODY_BYTES)
            return resp.status, _decode_http_body(raw, resp.headers.get("Content-Encoding"))
    except urllib.error.HTTPError as err:
        try:
            raw = err.read(MAX_BODY_BYTES)
        except Exception:
            raw = b""
        return err.code, _decode_http_body(raw, err.headers.get("Content-Encoding"))


def http_post(url, data, headers=None, timeout=None):
    hdrs = dict(headers or {})
    if isinstance(data, str):
        data = data.encode("utf-8")
    wait = (timeout if timeout else REQUEST_TIMEOUT_MS / 1000.0)
    if _HAS_REQUESTS:
        resp = requests.post(url, data=data, headers=hdrs, timeout=wait)
        raw = resp.content[:MAX_BODY_BYTES]
        return resp.status_code, raw.decode("utf-8", "replace")
    req = urllib.request.Request(url, data=data, headers=hdrs, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=wait) as resp:
            raw = resp.read(MAX_BODY_BYTES)
            return resp.status, _decode_http_body(raw, resp.headers.get("Content-Encoding"))
    except urllib.error.HTTPError as err:
        try:
            raw = err.read(MAX_BODY_BYTES)
        except Exception:
            raw = b""
        return err.code, _decode_http_body(raw, err.headers.get("Content-Encoding"))


def api_get(path, params):
    query = build_query(params) if params else ""
    relative = "/" + path + ("" if query == "" else "?" + query)
    body = None
    for _ in range(2):
        try:
            _status, body = http_get(BASE_URL + relative, {"User-Agent": "okhttp/4.9.3"})
            break
        except Exception:
            body = None
    if body is None:
        raise Exception("牛牛视频请求失败，请检查网络后重试")
    text = decode_body(relative, body)
    try:
        payload = json.loads(text)
    except Exception:
        raise Exception("牛牛视频接口返回内容无法解析")
    if not isinstance(payload, dict):
        raise Exception("牛牛视频接口返回内容无效")
    try:
        status = int(payload.get("status"))
    except Exception:
        status = None
    if status != 0:
        message = clean_text(payload.get("msg")) or "请求未完成"
        raise Exception("牛牛视频接口返回：" + message)
    return payload.get("data")


# ---------------- 数据整理 ----------------

def parse_positive_int(value, fallback):
    text = ("" if value is None else str(value)).strip()
    if re.fullmatch(r"\d+", text):
        number = int(text)
        if number >= 1:
            return number
    return fallback


def tags_of(value):
    result = []
    for part in re.split(r"[,/，、]", clean_text(value)):
        tag = part.strip()
        if tag != "" and tag not in result and len(result) < 16:
            result.append(tag)
    return result


def category_name_of(cid):
    text = "" if cid is None else str(cid)
    for entry in CATEGORY_DEFS:
        if entry["id"] == text:
            return entry["name"]
    return ""


def category_id_of(name):
    text = "" if name is None else str(name)
    for entry in CATEGORY_DEFS:
        if entry["name"] == text:
            return entry["id"]
    return ""



# ---------------- 封面（按牛牛 APP 的海报规则重写/解密） ----------------

_COVER_RULES = {"at": 0.0, "by_host": {}}
_COVER_CACHE = {}
_COVER_CACHE_ORDER = []
_COVER_LOCK = threading.Lock()
_COVER_SERVER = {"port": 0, "server": None}
COVER_UA_DEFAULT = "Mozilla/5.0"

COVER_RULE_FALLBACK = {
    "www.91gc.com": {"marker": "www.91gc.com", "origin": "https://mg00gx.xmyuen.com", "mode": "aes_base64",
                     "key": "gFzviOY0zOxVq1cu", "iv": "ZmA0Osl677UdSrl0"},
    "www.dle.com": {"marker": "www.dle.com", "origin": "https://fwtnvtxbqkcr.asigoo.com", "mode": "xor_100",
                    "key": "2020-zq3-888"},
    "www.hgai.com": {"marker": "www.hgai.com", "origin": "https://pic.hfdqcn.cn", "mode": "aes_raw",
                     "key": "f5d965df75336270", "iv": "97b60394abc2fbe1"},
    "www.hsck.com": {"marker": "www.hsck.com", "origin": "https://23.225.11.173:8443", "mode": "rewrite_only"},
    "www.mgsp.com": {"marker": "www.mgsp.com", "origin": "https://biii.winitss.cn", "mode": "aes_filename_md5"},
    "www.newwy.com": {"marker": "www.newwy.com", "origin": "https://js.byznzb.com", "mode": "aes_ecb_base64",
                      "key": "976f97d638360cde"},
    "www.ppcg.com": {"marker": "www.ppcg.com", "origin": "https://pic.ollkqg.cn", "mode": "aes_raw",
                     "key": "f5d965df75336270", "iv": "97b60394abc2fbe1"},
    "www.xjimg.com": {"marker": "www.xjimg.com", "origin": "https://p15.xjqxw.com", "mode": "rewrite_only"},
}

MAX_DECRYPT_BYTES = 300 * 1024 * 1024
_CENC_CACHE = {}
_CENC_ORDER = []
_CENC_LOCK = threading.Lock()
_CENC_MAX_ENTRIES = 3


def _fetch_bytes(url, user_agent="", timeout=20.0, tries=3):
    last = None
    headers = {"User-Agent": user_agent or COVER_UA_DEFAULT}
    # 部分封面规则会把域名重写成 IP（如 https://23.x.x.x:8443），证书与 IP 不匹配，
    # 这里只拉取封面图片，跳过证书校验以免被误判为失败。
    ssl_ctx = None
    if url.lower().startswith("https://"):
        try:
            import ssl
            ssl_ctx = ssl._create_unverified_context()
        except Exception:
            ssl_ctx = None
    for _ in range(tries):
        try:
            request = urllib.request.Request(url, headers=headers)
            if ssl_ctx is not None:
                with urllib.request.urlopen(request, timeout=timeout, context=ssl_ctx) as response:
                    data = response.read(MAX_COVER_BYTES + 1)
                    encoding = (response.headers.get("Content-Encoding") or "").lower()
            else:
                with urllib.request.urlopen(request, timeout=timeout) as response:
                    data = response.read(MAX_COVER_BYTES + 1)
                    encoding = (response.headers.get("Content-Encoding") or "").lower()
            if encoding == "gzip":
                data = gzip.decompress(data)
            if len(data) > MAX_COVER_BYTES:
                raise Exception("封面文件过大")
            return data
        except Exception as err:
            last = err
            time.sleep(0.5)
    raise last


def _cover_rules():
    now = time.time()
    with _COVER_LOCK:
        if _COVER_RULES["by_host"] and now - _COVER_RULES["at"] < COVER_RULES_TTL:
            return _COVER_RULES["by_host"]
    by_host = {}
    try:
        data = api_get("images/poster-rules", [["version", "0" * 64]])
        for rule in (data or {}).get("rules") or []:
            marker = clean_text(rule.get("marker")).lower()
            if marker:
                by_host[marker] = rule
    except Exception:
        by_host = {}
    if not by_host:
        # 接口失败时用内置兜底规则，与 JS 版保持同步
        for marker, rule in COVER_RULE_FALLBACK.items():
            by_host[marker] = dict(rule)
    with _COVER_LOCK:
        _COVER_RULES["by_host"] = by_host
        _COVER_RULES["at"] = now if by_host else 0.0
    return by_host


def _cover_rule_for(url):
    try:
        host = (urllib.parse.urlparse(url).hostname or "").lower()
    except Exception:
        return None
    if host == "":
        return None
    return _cover_rules().get(host)


def _cover_rewrite(url, rule):
    origin = clean_text(rule.get("origin"))
    if origin == "":
        return url
    parts = urllib.parse.urlparse(url)
    out = origin.rstrip("/") + (parts.path or "")
    if parts.query:
        out += "?" + parts.query
    return out


def _is_cover_image(data):
    if not data:
        return False
    if data[:3] == b"\xff\xd8\xff" or data[:8] == b"\x89PNG\r\n\x1a\n":
        return True
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return True
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return True
    if len(data) >= 12 and data[4:8] == b"ftyp" and data[8:12] in (b"avif", b"avis", b"heic", b"heix", b"hevc", b"hevx", b"mif1"):
        return True
    return False


def _aes_cbc_decrypt_py(key, iv, data):
    w = _key_expand_128(key)
    out = bytearray()
    prev = iv
    total = len(data) - (len(data) % 16)
    for off in range(0, total, 16):
        block = data[off:off + 16]
        plain = _aes128_decrypt_block(block, w)
        out.extend(bytes(a ^ b for a, b in zip(plain, prev)))
        prev = block
    return bytes(out)


def _aes_cbc_decrypt(key, iv, data):
    if _HAS_CRYPTO:
        return _AES_MOD.new(key, _AES_MOD.MODE_CBC, iv).decrypt(data)
    if len(key) != 16:
        raise Exception("不支持的 AES 密钥长度")
    return _aes_cbc_decrypt_py(key, iv, data)


def _cover_decode(data, rule, path):
    if _is_cover_image(data):
        return data
    mode = clean_text(rule.get("mode"))
    key_text = clean_text(rule.get("key"))
    iv_text = clean_text(rule.get("iv"))
    if mode == "xor_100":
        if key_text == "":
            return data
        key = key_text.encode("utf-8")
        out = bytearray(data)
        for i in range(min(100, len(out))):
            out[i] ^= key[i % len(key)]
        return bytes(out)
    if mode in ("aes_raw", "aes_base64"):
        key = key_text.encode("utf-8")
        iv = iv_text.encode("utf-8")
        if len(key) not in (16, 24, 32) or len(iv) != 16:
            return data
        plain = _aes_cbc_decrypt(key, iv, data)
        plain = pkcs7_unpad(plain) or plain
        if mode == "aes_base64":
            plain = base64.b64decode(plain)
        return plain
    if mode == "aes_filename_md5":
        name = (path or "").rsplit("/", 1)[-1]
        if "." in name:
            name = name.rsplit(".", 1)[0]
        if name == "":
            return data
        key = hashlib.md5(name.encode("utf-8")).digest()
        plain = _aes_cbc_decrypt(key, key, data)
        return pkcs7_unpad(plain) or plain
    if mode == "aes_ecb_base64":
        key = key_text.encode("utf-8")
        if len(key) not in (16, 24, 32) or len(data) % 16 != 0:
            return data
        plain = _aes128_ecb_decrypt(key, data)
        plain = pkcs7_unpad(plain) or plain
        return base64.b64decode(plain)
    return data


def _cover_fetch_decoded(url):
    rule = _cover_rule_for(url)
    if rule is None:
        return None
    path = urllib.parse.urlparse(url).path or ""
    try:
        raw = _fetch_bytes(_cover_rewrite(url, rule), clean_text(rule.get("user_agent")))
    except Exception:
        return None
    try:
        data = _cover_decode(raw, rule, path)
    except Exception:
        return None
    return data if _is_cover_image(data) else None


def _cover_bytes_cached(url):
    now = time.time()
    with _COVER_LOCK:
        hit = _COVER_CACHE.get(url)
        if hit and hit[0] > now:
            return hit[1]
    data = _cover_fetch_decoded(url)
    if data is None:
        return None
    with _COVER_LOCK:
        _COVER_CACHE[url] = (now + 3600, data)
        _COVER_CACHE_ORDER.append(url)
        while len(_COVER_CACHE_ORDER) > COVER_CACHE_MAX:
            old = _COVER_CACHE_ORDER.pop(0)
            _COVER_CACHE.pop(old, None)
    return data


def _cover_mime(data):
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return "image/jpeg"


def _mp4_boxes(buf, start, end):
    boxes = []
    off = start
    while off + 8 <= end:
        size = struct.unpack(">I", buf[off:off + 4])[0]
        typ = buf[off + 4:off + 8].decode("latin1")
        hdr = 8
        if size == 1:
            size = struct.unpack(">Q", buf[off + 8:off + 16])[0]
            hdr = 16
        elif size == 0:
            size = end - off
        if size < hdr:
            break
        boxes.append((typ, off, size, hdr))
        if off + size > end:
            # 盒跨越当前读取窗口（常见于头部只读了 mdat 前缀）：保留声明尺寸后停止
            break
        off += size
    return boxes


def _mp4_find(boxes, typ):
    for box in boxes:
        if box[0] == typ:
            return box
    return None


def _mp4_box_bytes(typ, payload):
    return struct.pack(">I", len(payload) + 8) + typ.encode("latin1") + payload


def _mp4_track(buf, trak):
    cur = trak
    for name in ("mdia", "minf", "stbl"):
        cur = _mp4_find(_mp4_boxes(buf, cur[1] + cur[3], cur[1] + cur[2]), name)
        if cur is None:
            return None
    children = _mp4_boxes(buf, cur[1] + cur[3], cur[1] + cur[2])
    def payload_of(name):
        box = _mp4_find(children, name)
        if box is None:
            return None
        return buf[box[1] + box[3]:box[1] + box[2]]
    stsd = payload_of("stsd")
    stsz = payload_of("stsz")
    stsc = payload_of("stsc")
    senc = payload_of("senc")
    stco = payload_of("stco")
    co64 = payload_of("co64")
    if not stsd or not stsz or not stsc or not senc:
        return None
    codec = stsd[12:16].decode("latin1")
    if codec.startswith("enc"):
        fr = stsd.find(b"frma")
        if fr > 0:
            codec = stsd[fr + 4:fr + 8].decode("latin1")
    sample_size, sample_count = struct.unpack(">II", stsz[4:12])
    if sample_size:
        sizes = [sample_size] * sample_count
    else:
        sizes = list(struct.unpack(">%dI" % sample_count, stsz[12:12 + 4 * sample_count]))
    if stco:
        n = struct.unpack(">I", stco[4:8])[0]
        chunk_offsets = list(struct.unpack(">%dI" % n, stco[8:8 + 4 * n]))
    elif co64:
        n = struct.unpack(">I", co64[4:8])[0]
        chunk_offsets = list(struct.unpack(">%dQ" % n, co64[8:8 + 8 * n]))
    else:
        return None
    entry_count = struct.unpack(">I", stsc[4:8])[0]
    entries = [struct.unpack(">III", stsc[8 + 12 * i:8 + 12 * (i + 1)]) for i in range(entry_count)]
    counts = []
    nchunks = len(chunk_offsets)
    for idx, entry in enumerate(entries):
        first_chunk, spc, _sdi = entry
        nxt = entries[idx + 1][0] if idx + 1 < len(entries) else nchunks + 1
        for _ in range(first_chunk, nxt):
            counts.append(spc)
    offsets = []
    si = 0
    for cidx, coff in enumerate(chunk_offsets):
        if cidx >= len(counts):
            break
        cur = coff
        for _ in range(counts[cidx]):
            if si >= sample_count:
                break
            offsets.append(cur)
            cur += sizes[si]
            si += 1
    flags = struct.unpack(">I", senc[:4])[0] & 0xffffff
    sc = struct.unpack(">I", senc[4:8])[0]
    ivs = []
    pos = 8
    for _ in range(sc):
        ivs.append(senc[pos:pos + 8])
        pos += 8
        if flags & 0x2:
            nsub = struct.unpack(">H", senc[pos:pos + 2])[0]
            pos += 2 + 6 * nsub
    return {"codec": codec, "sizes": sizes, "offsets": offsets, "ivs": ivs, "flags": flags}


def _aes128_encrypt_block(block, w):
    state = _add_round_key(list(block), w, 0)
    for rnd in range(1, 10):
        state = [_SBOX[b] for b in state]
        state = _shift_rows(state)
        state = _mix_columns(state)
        state = _add_round_key(state, w, rnd)
    state = [_SBOX[b] for b in state]
    state = _shift_rows(state)
    state = _add_round_key(state, w, 10)
    return bytes(state)


def _shift_rows(state):
    out = [0] * 16
    for r in range(4):
        for c in range(4):
            out[4 * c + r] = state[4 * ((c + r) % 4) + r]
    return out


def _mix_columns(state):
    out = list(state)
    for c in range(4):
        i = 4 * c
        a0, a1, a2, a3 = state[i], state[i + 1], state[i + 2], state[i + 3]
        out[i] = _gmul(a0, 2) ^ _gmul(a1, 3) ^ a2 ^ a3
        out[i + 1] = a0 ^ _gmul(a1, 2) ^ _gmul(a2, 3) ^ a3
        out[i + 2] = a0 ^ a1 ^ _gmul(a2, 2) ^ _gmul(a3, 3)
        out[i + 3] = _gmul(a0, 3) ^ a1 ^ a2 ^ _gmul(a3, 2)
    return out


_AES_TE0 = []
_AES_TE1 = []
_AES_TE2 = []
_AES_TE3 = []
for _s in _SBOX:
    _s2 = ((_s << 1) ^ 0x1b) & 0xff if (_s & 0x80) else (_s << 1) & 0xff
    _s3 = _s2 ^ _s
    _w = (_s2 << 24) | (_s << 16) | (_s << 8) | _s3
    _AES_TE0.append(_w)
    _AES_TE1.append(((_w >> 8) | (_w << 24)) & 0xffffffff)
    _AES_TE2.append(((_w >> 16) | (_w << 16)) & 0xffffffff)
    _AES_TE3.append(((_w >> 24) | (_w << 8)) & 0xffffffff)


def _aes128_fast_schedule(key):
    w = [(key[4 * i] << 24) | (key[4 * i + 1] << 16) | (key[4 * i + 2] << 8) | key[4 * i + 3] for i in range(4)]
    rcon = [0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x80, 0x1b, 0x36]
    for i in range(4, 44):
        temp = w[i - 1]
        if i % 4 == 0:
            temp = ((temp << 8) | (temp >> 24)) & 0xffffffff
            temp = ((_SBOX[temp >> 24] << 24) | (_SBOX[(temp >> 16) & 0xff] << 16) |
                    (_SBOX[(temp >> 8) & 0xff] << 8) | _SBOX[temp & 0xff]) ^ (rcon[i // 4 - 1] << 24)
        w.append(w[i - 4] ^ temp)
    return w


def _aes128_fast_encrypt(block_int, rk):
    te0, te1, te2, te3 = _AES_TE0, _AES_TE1, _AES_TE2, _AES_TE3
    sbox = _SBOX
    s0 = (block_int >> 96) ^ rk[0]
    s1 = ((block_int >> 64) & 0xffffffff) ^ rk[1]
    s2 = ((block_int >> 32) & 0xffffffff) ^ rk[2]
    s3 = (block_int & 0xffffffff) ^ rk[3]
    for r in range(1, 10):
        t0 = te0[(s0 >> 24) & 0xff] ^ te1[(s1 >> 16) & 0xff] ^ te2[(s2 >> 8) & 0xff] ^ te3[s3 & 0xff] ^ rk[4 * r]
        t1 = te0[(s1 >> 24) & 0xff] ^ te1[(s2 >> 16) & 0xff] ^ te2[(s3 >> 8) & 0xff] ^ te3[s0 & 0xff] ^ rk[4 * r + 1]
        t2 = te0[(s2 >> 24) & 0xff] ^ te1[(s3 >> 16) & 0xff] ^ te2[(s0 >> 8) & 0xff] ^ te3[s1 & 0xff] ^ rk[4 * r + 2]
        t3 = te0[(s3 >> 24) & 0xff] ^ te1[(s0 >> 16) & 0xff] ^ te2[(s1 >> 8) & 0xff] ^ te3[s2 & 0xff] ^ rk[4 * r + 3]
        s0, s1, s2, s3 = t0, t1, t2, t3
    a0, a1, a2, a3 = s0, s1, s2, s3
    s0 = ((sbox[(a0 >> 24) & 0xff] << 24) | (sbox[(a1 >> 16) & 0xff] << 16) |
          (sbox[(a2 >> 8) & 0xff] << 8) | sbox[a3 & 0xff]) ^ rk[40]
    s1 = ((sbox[(a1 >> 24) & 0xff] << 24) | (sbox[(a2 >> 16) & 0xff] << 16) |
          (sbox[(a3 >> 8) & 0xff] << 8) | sbox[a0 & 0xff]) ^ rk[41]
    s2 = ((sbox[(a2 >> 24) & 0xff] << 24) | (sbox[(a3 >> 16) & 0xff] << 16) |
          (sbox[(a0 >> 8) & 0xff] << 8) | sbox[a1 & 0xff]) ^ rk[42]
    s3 = ((sbox[(a3 >> 24) & 0xff] << 24) | (sbox[(a0 >> 16) & 0xff] << 16) |
          (sbox[(a1 >> 8) & 0xff] << 8) | sbox[a2 & 0xff]) ^ rk[43]
    return (s0 << 96) | (s1 << 64) | (s2 << 32) | s3


def _aes_cenc_ctr(key, iv16, data):
    if _HAS_CRYPTO:
        try:
            return _AES_MOD.new(key, _AES_MOD.MODE_CTR, nonce=b"", initial_value=iv16).decrypt(data)
        except Exception:
            pass
    rk = _aes128_fast_schedule(key)
    ctr = int.from_bytes(iv16, "big")
    out = bytearray(len(data))
    off = 0
    total = len(data)
    while off < total:
        ks = _aes128_fast_encrypt(ctr, rk)
        n = 16 if off + 16 <= total else total - off
        if n == 16:
            out[off:off + 16] = ((int.from_bytes(data[off:off + 16], "big") ^ ks).to_bytes(16, "big"))
        else:
            ks_bytes = ks.to_bytes(16, "big")
            for i in range(n):
                out[off + i] = data[off + i] ^ ks_bytes[i]
        off += 16
        ctr = (ctr + 1) & ((1 << 128) - 1)
    return bytes(out)


def _aes_cenc_ctr_at(key, iv8, data, offset_in_sample):
    skip = offset_in_sample % 16
    ctr_int = int.from_bytes(iv8 + b"\x00" * 8, "big") + (offset_in_sample // 16)
    start_counter = ctr_int & ((1 << 128) - 1)
    if _HAS_CRYPTO:
        try:
            if skip:
                stream = _AES_MOD.new(key, _AES_MOD.MODE_CTR, nonce=b"",
                                      initial_value=start_counter.to_bytes(16, "big")).encrypt(
                    b"\x00" * skip + data)
                return bytes(a ^ b for a, b in zip(data, stream[skip:]))
            return _AES_MOD.new(key, _AES_MOD.MODE_CTR, nonce=b"",
                                initial_value=start_counter.to_bytes(16, "big")).decrypt(data)
        except Exception:
            pass
    rk = _aes128_fast_schedule(key)
    total = len(data) + skip
    buf = bytearray(total)
    ctr = start_counter
    off = 0
    while off < total:
        ks = _aes128_fast_encrypt(ctr, rk).to_bytes(16, "big")
        n = 16 if off + 16 <= total else total - off
        buf[off:off + n] = ks[:n]
        off += 16
        ctr = (ctr + 1) & ((1 << 128) - 1)
    return bytes(a ^ b for a, b in zip(data, buf[skip:]))


def _cenc_update_offsets(buf, box, delta):
    typ, off, size, hdr = box
    data = buf[off + hdr:off + size]
    if typ == "stco":
        n = struct.unpack(">I", data[4:8])[0]
        vals = [v + delta for v in struct.unpack(">%dI" % n, data[8:8 + 4 * n])]
        data = data[:8] + struct.pack(">%dI" % n, *vals) + data[8 + 4 * n:]
    else:
        n = struct.unpack(">I", data[4:8])[0]
        vals = [v + delta for v in struct.unpack(">%dQ" % n, data[8:8 + 8 * n])]
        data = data[:8] + struct.pack(">%dQ" % n, *vals) + data[8 + 8 * n:]
    return _mp4_box_bytes(typ, data)


def _cenc_rewrite_stsd(buf, box):
    typ, off, size, hdr = box
    full = buf[off + hdr:off + hdr + 8]
    entry_count = struct.unpack(">I", full[4:8])[0]
    pos = off + hdr + 8
    entries = []
    for _ in range(entry_count):
        esize = struct.unpack(">I", buf[pos:pos + 4])[0]
        etype = buf[pos + 4:pos + 8].decode("latin1")
        if etype in ("encv", "enca"):
            chdr = 78 if etype == "encv" else 28
            subpos = pos + 8 + chdr
            kept = b""
            codec = ""
            for sb in _mp4_boxes(buf, subpos, pos + esize):
                st, sb_off, sb_size, _sb_hdr = sb
                if st == "sinf":
                    fr = buf.find(b"frma", sb_off, sb_off + sb_size)
                    if fr > 0:
                        codec = buf[fr + 4:fr + 8].decode("latin1")
                    continue
                kept += buf[sb_off:sb_off + sb_size]
            if codec == "":
                codec = "avc1" if etype == "encv" else "mp4a"
            entries.append(_mp4_box_bytes(codec, buf[pos + 8:pos + 8 + chdr] + kept))
        else:
            entries.append(buf[pos:pos + esize])
        pos += esize
    return _mp4_box_bytes("stsd", full + b"".join(entries))


def _cenc_rewrite_box(buf, box, delta):
    typ, off, size, hdr = box
    children = _mp4_boxes(buf, off + hdr, off + size)
    inner = b""
    for cb in children:
        ct = cb[0]
        if typ == "stbl" and ct in ("senc", "saio", "saiz", "sgpd", "sbgp"):
            continue
        if ct == "stsd":
            inner += _cenc_rewrite_stsd(buf, cb)
        elif ct in ("moov", "trak", "mdia", "minf", "stbl"):
            inner += _cenc_rewrite_box(buf, cb, delta)
        elif ct in ("stco", "co64"):
            inner += _cenc_update_offsets(buf, cb, delta)
        elif ct == "free":
            continue
        else:
            inner += buf[cb[1]:cb[1] + cb[2]]
    return _mp4_box_bytes(typ, inner)


def _cenc_http_range(url, start, end, timeout=20):
    headers = {"User-Agent": COVER_UA_DEFAULT, "Range": "bytes=%d-%d" % (start, end)}
    req = urllib.request.Request(url, headers=headers)
    ctx = None
    if url.lower().startswith("https://"):
        try:
            import ssl
            ctx = ssl._create_unverified_context()
        except Exception:
            ctx = None
    with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
        data = resp.read()
        status = getattr(resp, "status", 200)
        content_range = resp.headers.get("Content-Range") or ""
        total = None
        m = re.match(r"bytes\s+\d+-\d+/(\d+)", content_range)
        if m:
            total = int(m.group(1))
        elif status == 200:
            total = len(data)
        if status == 200 and start > 0:
            data = data[start:]
        if status == 200 and end >= 0:
            data = data[:end - start + 1]
        return data, total


class _CencMedia(object):
    """按 HTTP Range 按需解密 keymp4：只读 Header 重建明文 moov，读数据时逐样本 AES-CTR 解密。"""

    CHUNK_SIZE = 2 * 1024 * 1024

    def __init__(self, url, key_hex):
        self.url = url
        self.key = bytes.fromhex(key_hex)
        self.lock = threading.RLock()
        self.total = 0
        self.new_total = 0
        self.segments = []      # (out_start, out_end, kind, payload)
        self.tracks = []
        self.new_moov = b""
        self.meta_ready = False
        self.last_used = time.time()
        self._ensure_meta()

    def _fetch_head(self):
        # 先读 2MB 头部；若服务器忽略 Range 返回整文件则直接使用
        limit = self.CHUNK_SIZE - 1
        data, total = _cenc_http_range(self.url, 0, limit)
        self.total = total or len(data)
        return data, len(data) >= self.total

    def _ensure_meta(self):
        with self.lock:
            if self.meta_ready:
                return
            head, full = self._fetch_head()
            top = _mp4_boxes(head, 0, len(head))
            moov = _mp4_find(top, "moov")
            mdat = _mp4_find(top, "mdat")
            if (moov is None or mdat is None) and not full:
                # 继续补齐到 mdat 头（通常几 KB 内）
                more, _t = _cenc_http_range(self.url, len(head), min(self.total - 1, len(head) + 128 * 1024 - 1))
                head = head + more
                if not full:
                    # 仍需保证 total 已知
                    pass
                top = _mp4_boxes(head, 0, len(head))
                moov = _mp4_find(top, "moov")
                mdat = _mp4_find(top, "mdat")
            if moov is None or mdat is None:
                raise Exception("牛牛视频加密结构无效")
            # 头部窗口至少完整覆盖 moov；若 moov 被截断则补齐
            if moov[1] + moov[2] > len(head):
                need = moov[1] + moov[2]
                more, _t = _cenc_http_range(self.url, len(head), need - 1)
                head = head + more
                top = _mp4_boxes(head, 0, len(head))
                moov = _mp4_find(top, "moov")
                mdat = _mp4_find(top, "mdat")
                if moov is None or mdat is None:
                    raise Exception("牛牛视频加密结构无效")
            tracks = []
            for trak in [b for b in _mp4_boxes(head, moov[1] + moov[3], moov[1] + moov[2]) if b[0] == "trak"]:
                tr = _mp4_track(head, trak)
                if tr is not None:
                    if tr["flags"] & 0x2:
                        raise Exception("牛牛视频加密模式暂不支持")
                    if len(tr["offsets"]) != len(tr["sizes"]) or len(tr["ivs"]) < len(tr["sizes"]):
                        raise Exception("牛牛视频加密样本表无效")
                    tracks.append(tr)
            if not tracks:
                raise Exception("牛牛视频加密轨道无效")
            trial = _cenc_rewrite_box(head, moov, 0)
            delta = len(trial) - moov[2]
            new_moov = _cenc_rewrite_box(head, moov, delta)
            if len(new_moov) != len(trial):
                raise Exception("牛牛视频加密 moov 重建失败")
            self.tracks = tracks
            self.new_moov = new_moov
            segments = []
            out_pos = 0
            self.mdat_out_start = 0
            self.mdat_shift = 0
            for box in top:
                typ, off, size, hdr = box
                if typ == "moov":
                    size_out = len(new_moov)
                    segments.append((out_pos, out_pos + size_out, "moov", off, size, delta))
                    out_pos += size_out
                elif typ == "mdat":
                    # mdat 的 box 头（8/16 字节）必须原样保留，其后才是加密样本数据；
                    # 否则解密后的 MP4 缺少 mdat 头，播放器无法解析，短剧无法播放。
                    segments.append((out_pos, out_pos + hdr, "raw", off, hdr, 0))
                    out_pos += hdr
                    self.mdat_out_start = out_pos
                    self.mdat_shift = delta
                    payload_size = size - hdr
                    segments.append((out_pos, out_pos + payload_size, "mdat", off + hdr, payload_size, delta))
                    out_pos += payload_size
                else:
                    segments.append((out_pos, out_pos + size, typ, off, size, 0))
                    out_pos += size
            # 若 head 未覆盖文件尾部，则补一个整体尾部段（原样透传，未加密区域）
            expected_total = self.total + delta
            if out_pos < expected_total:
                # 尾部按原始偏移 = out_start - delta 读取
                tail_orig_start = out_pos - delta
                segments.append((out_pos, expected_total, "tail", tail_orig_start, expected_total - out_pos, delta))
                out_pos = expected_total
            self.segments = segments
            self.new_total = out_pos
            self.head_data = head
            self.head_len = len(head)
            self.meta_ready = True

    def _plain_segment_bytes(self, seg, start, end):
        out_start, out_end, typ, off, size, shift = seg
        if typ == "moov":
            return self.new_moov[start - out_start:end - out_start]
        # 其他容器：原始字节直接取；头部窗口外的按需拉取
        orig_start = off + (start - out_start)
        orig_end = off + (end - out_start) - 1
        if orig_end < self.head_len:
            return self.head_data[orig_start:orig_end + 1]
        if orig_start >= self.head_len:
            data, _t = _cenc_http_range(self.url, orig_start, orig_end)
            return data
        a = self.head_data[orig_start:self.head_len]
        b, _t = _cenc_http_range(self.url, self.head_len, orig_end)
        return a + b

    def _mdat_payload_bytes(self, out_start, out_end):
        shift = self.mdat_shift
        orig_lo = out_start - shift
        orig_hi = out_end - 1 - shift
        # 找出与 [orig_lo, orig_hi] 相交的所有样本，扩展到样本边界再一次性拉取
        spans = []
        for tr in self.tracks:
            sizes = tr["sizes"]
            offsets = tr["offsets"]
            # 二分找第一个 offset+size > orig_lo
            lo, hi = 0, len(offsets)
            while lo < hi:
                mid = (lo + hi) // 2
                if offsets[mid] + sizes[mid] <= orig_lo:
                    lo = mid + 1
                else:
                    hi = mid
            i = lo
            while i < len(offsets) and offsets[i] <= orig_hi:
                spans.append((offsets[i], offsets[i] + sizes[i], tr, i))
                i += 1
        if not spans:
            raise Exception("牛牛视频加密片段缺失")
        spans.sort(key=lambda x: x[0])
        fetch_lo = min(x[0] for x in spans)
        fetch_hi = max(x[1] for x in spans) - 1
        # 限制单次读取窗口，防止 Range 过大
        want_lo = max(fetch_lo, orig_lo - (orig_lo - fetch_lo))
        raw, _t = _cenc_http_range(self.url, fetch_lo, fetch_hi)
        raw_len = fetch_hi - fetch_lo + 1
        if len(raw) != raw_len:
            raise Exception("牛牛视频加密片段读取不完整")
        buf = bytearray(raw)
        for start, end, tr, i in spans:
            # 样本在输出/原始流中的绝对区间
            sl = max(start, fetch_lo) - fetch_lo
            sr = min(end, fetch_hi + 1) - fetch_lo
            if sr <= sl:
                continue
            size = tr["sizes"][i]
            sample_off_in_this = (start - fetch_lo)
            off_in_sample = (sl + fetch_lo) - start
            plain = _aes_cenc_ctr_at(self.key, tr["ivs"][i], bytes(buf[sl:sr]), off_in_sample)
            buf[sl:sr] = plain
        slice_lo = orig_lo - fetch_lo
        slice_hi = orig_hi - fetch_lo + 1
        return bytes(buf[slice_lo:slice_hi])

    def read_range(self, start, end):
        with self.lock:
            self._ensure_meta()
            if start < 0 or end >= self.new_total or start > end:
                raise Exception("牛牛视频播放范围无效")
            out = bytearray()
            pos = start
            while pos <= end:
                seg = None
                for sg in self.segments:
                    if sg[0] <= pos < sg[1]:
                        seg = sg
                        break
                if seg is None:
                    raise Exception("牛牛视频输出布局无效")
                seg_start, seg_end, typ, off, size, shift = seg
                chunk_end = min(end, seg_end - 1)
                if typ == "mdat":
                    out += self._mdat_payload_bytes(pos, chunk_end + 1)
                else:
                    out += self._plain_segment_bytes(seg, pos, chunk_end + 1)
                pos = chunk_end + 1
            return bytes(out)


_CENC_MEDIA = {}
_CENC_MEDIA_ORDER = []


def _cenc_get_media(url, key_hex):
    cache_key = (url, key_hex)
    now = time.time()
    with _CENC_LOCK:
        media = _CENC_MEDIA.get(cache_key)
        if media is not None:
            media.last_used = now
            return media
    media = _CencMedia(url, key_hex)
    with _CENC_LOCK:
        _CENC_MEDIA[cache_key] = media
        _CENC_MEDIA_ORDER.append(cache_key)
        while len(_CENC_MEDIA_ORDER) > 4:
            old = _CENC_MEDIA_ORDER.pop(0)
            _CENC_MEDIA.pop(old, None)
        media.last_used = now
    return media


if BaseHTTPRequestHandler is not None:
    class _CoverHandler(BaseHTTPRequestHandler):
        def _send_local_file(self):
            query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            raw = (query.get("u") or [""])[0]
            key = (query.get("k") or [""])[0].strip()
            token = raw + "=" * (-len(raw) % 4)
            try:
                url = base64.urlsafe_b64decode(token).decode("utf-8", "replace")
            except Exception:
                self.send_response(400)
                self.end_headers()
                return
            try:
                media = _cenc_get_media(url, key)
                size = media.new_total
            except Exception:
                self.send_response(502)
                self.end_headers()
                return
            start = 0
            end = size - 1
            range_header = self.headers.get("Range") or ""
            range_match = re.match(r"bytes=(\d*)-(\d*)$", range_header.strip())
            if range_match and (range_match.group(1) != "" or range_match.group(2) != ""):
                if range_match.group(1) == "":
                    suffix = int(range_match.group(2))
                    start = max(0, size - suffix)
                else:
                    start = int(range_match.group(1))
                    if range_match.group(2) != "":
                        end = min(size - 1, int(range_match.group(2)))
                if start > end or start >= size:
                    self.send_response(416)
                    self.send_header("Content-Range", "bytes */%d" % size)
                    self.end_headers()
                    return
                self.send_response(206)
                self.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, size))
            else:
                self.send_response(200)
            self.send_header("Content-Type", "video/mp4")
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(end - start + 1))
            self.send_header("Cache-Control", "max-age=3600")
            self.end_headers()
            try:
                # 分块读取，避免一次解密超大范围
                pos = start
                while pos <= end:
                    piece_end = min(end, pos + 512 * 1024 - 1)
                    chunk = media.read_range(pos, piece_end)
                    self.wfile.write(chunk)
                    pos = piece_end + 1
            except Exception:
                return

        def do_HEAD(self):
            try:
                if not self.path.startswith("/niuniu/decrypt"):
                    self.send_response(404)
                    self.end_headers()
                    return
                query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                raw = (query.get("u") or [""])[0]
                key = (query.get("k") or [""])[0].strip()
                token = raw + "=" * (-len(raw) % 4)
                url = base64.urlsafe_b64decode(token).decode("utf-8", "replace")
                media = _cenc_get_media(url, key)
                self.send_response(200)
                self.send_header("Content-Type", "video/mp4")
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Length", str(media.new_total))
                self.end_headers()
            except Exception:
                try:
                    self.send_response(404)
                    self.end_headers()
                except Exception:
                    pass

        def do_GET(self):
            try:
                if self.path.startswith("/niuniu/decrypt"):
                    self._send_local_file()
                    return
                query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                raw = (query.get("u") or [""])[0]
                token = raw + "=" * (-len(raw) % 4)
                url = base64.urlsafe_b64decode(token).decode("utf-8", "replace")
                data = _cover_bytes_cached(url)
                if data is None:
                    rule = _cover_rule_for(url)
                    if rule is not None:
                        self.send_response(302)
                        self.send_header("Location", _cover_rewrite(url, rule))
                        self.end_headers()
                        return
                    self.send_response(404)
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Type", _cover_mime(data))
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "max-age=86400")
                self.end_headers()
                self.wfile.write(data)
            except Exception:
                try:
                    self.send_response(404)
                    self.end_headers()
                except Exception:
                    pass

        def log_message(self, *args):
            return


def _ensure_cover_server():
    with _COVER_LOCK:
        if _COVER_SERVER["port"]:
            return _COVER_SERVER["port"]
    if ThreadingHTTPServer is None:
        return 0
    try:
        server = ThreadingHTTPServer(("127.0.0.1", 0), _CoverHandler)
    except Exception:
        return 0
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    with _COVER_LOCK:
        _COVER_SERVER["port"] = port
        _COVER_SERVER["server"] = server
    return port


def cover_url_for(original):
    url = clean_text(original)
    if url == "":
        return ""
    rule = _cover_rule_for(url)
    if rule is None:
        return url
    port = _ensure_cover_server()
    if port <= 0:
        return _cover_rewrite(url, rule)
    token = base64.urlsafe_b64encode(url.encode("utf-8")).decode("ascii").rstrip("=")
    return "http://127.0.0.1:%d/niuniu/cover?u=%s" % (port, token)


def _cover_warm(urls):
    for url in urls:
        try:
            _cover_bytes_cached(url)
        except Exception:
            continue

def drama_of(row, category_name):
    if not isinstance(row, dict):
        return None
    raw_id = row.get("vod_id")
    vid = ("" if raw_id is None else str(raw_id)).strip()
    if not re.fullmatch(r"\d+", vid):
        return None
    name = clean_text(row.get("vod_name"))
    if name == "":
        return None
    intro = clean_text(row.get("vod_blurb") or row.get("vod_content"))
    drama = {
        "id": vid,
        "source": "niuniu",
        "sourceId": vid,
        "title": name,
        "name": name,
        "intro": intro,
        "desc": intro,
        "cover": clean_text(row.get("vod_pic")),
        "badge": clean_text(row.get("vod_remarks")),
        "tags": tags_of(row.get("vod_class")),
    }
    total = parse_positive_int(row.get("vod_total"), 0)
    if total == 0:
        remark = clean_text(row.get("vod_remarks"))
        m = re.search(r"(\d+)\s*[集期]", remark)
        if m:
            total = parse_positive_int(m.group(1), 0)
    if total > 0:
        drama["totalEpisode"] = total
    score = clean_text(row.get("vod_score") or row.get("vod_douban_score"))
    if score != "":
        drama["score"] = score
    category = clean_text(category_name)
    if category == "":
        category = category_name_of(row.get("type_id"))
    if category != "":
        drama["category"] = category
        drama["categoryName"] = category
    pub = clean_text(row.get("vod_pubdate"))
    if pub != "":
        drama["onlineDate"] = pub
    return drama


def to_item(drama):
    item = {
        "vod_id": drama.get("sourceId", ""),
        "vod_name": drama.get("name", ""),
        "vod_pic": cover_url_for(drama.get("cover", "")),
        "vod_remarks": drama.get("badge", ""),
        "vod_content": drama.get("intro", ""),
    }
    if drama.get("category"):
        item["type_name"] = drama["category"]
    if drama.get("score"):
        item["vod_score"] = drama["score"]
        item["vod_douban_score"] = drama["score"]
    if drama.get("onlineDate"):
        date_text = drama["onlineDate"]
        item["vod_year"] = date_text[:4] if re.match(r"\d{4}", date_text) else date_text
    if drama.get("totalEpisode"):
        item["vod_total"] = drama["totalEpisode"]
    return item


# ---------------- 接口 ----------------

def list_page(page_number, category, keyword):
    params = [["page", page_number]]
    if keyword != "":
        params.append(["wd", keyword])
    if category != "":
        params.append(["type_id", category])
    rows = api_get("list", params)
    if not isinstance(rows, list):
        raise Exception("牛牛视频列表数据格式无效")
    items = []
    browsing = "" if category == "" else category_name_of(category)
    for row in rows:
        drama = drama_of(row, browsing)
        if drama is not None:
            items.append(drama)
    return {"items": items, "hasMore": len(rows) >= PAGE_SIZE}


_DETAIL_CACHE = {}


def detail_data(source_id):
    now = time.time()
    cached = _DETAIL_CACHE.get(source_id)
    if cached and cached[0] > now:
        return cached[1]
    data = api_get("detail", [["vod_id", source_id]])
    if not isinstance(data, dict):
        raise Exception("牛牛视频详情数据格式无效")
    _DETAIL_CACHE[source_id] = (now + DETAIL_TTL_MS / 1000.0, data)
    return data


def parse_header_text(text):
    result = {}
    if isinstance(text, dict):
        for k, v in text.items():
            key = clean_text(k).lower()
            value = clean_text(v)
            if key != "" and value != "":
                result[key] = value
        return result
    for raw in ("" if text is None else str(text)).splitlines():
        cut = raw.find(":")
        if cut > 0:
            key = raw[:cut].strip().lower()
            value = raw[cut + 1:].strip()
            if key != "" and value != "":
                result[key] = value
    return result


def _looks_playable(url):
    text = str(url or "").strip().lower()
    if not text.startswith("http://") and not text.startswith("https://"):
        return False
    return ".m3u8" in text or ".mp4" in text or ".flv" in text


def _pick_play_url(node, depth=0):
    if depth > 6:
        return ""
    if isinstance(node, str):
        return node.strip() if _looks_playable(node) else ""
    if isinstance(node, list):
        for row in node:
            found = _pick_play_url(row, depth + 1)
            if found != "":
                return found
        return ""
    if not isinstance(node, dict):
        return ""
    streams = node.get("streams")
    if isinstance(streams, dict):
        for key in ("main", "hevc", "preview"):
            found = _pick_play_url(streams.get(key), depth + 1)
            if found != "":
                return found
    for key in ("url", "play_url", "playUrl"):
        found = _pick_play_url(node.get(key), depth + 1)
        if found != "":
            return found
    for value in node.values():
        if isinstance(value, (dict, list)):
            found = _pick_play_url(value, depth + 1)
            if found != "":
                return found
    return ""


def _request_text(use_post, url, body, headers, attempts=2):
    last = None
    for _ in range(attempts):
        try:
            if use_post:
                _status, text = http_post(url, body, headers)
            else:
                _status, text = http_get(url, headers)
            if text:
                return text
        except Exception as err:
            last = err
            time.sleep(0.6)
    if last is not None:
        raise last
    return ""


def _decode_madou(defn, token, target, payload):
    path = defn["path"].split("?")[0]
    jx2_url = defn["base"] + path.rsplit("/", 1)[0] + "/jx2.php"
    encoded = json.dumps({
        "nndata": payload.get("data"),
        "nnid": token,
        "nndz": base64.b64encode(target.encode("utf-8")).decode("utf-8"),
    }, ensure_ascii=False, separators=(",", ":"))
    body = base64.b64encode(encoded.encode("utf-8")).decode("utf-8")
    try:
        _status, text = _request_text(True, jx2_url, body, {"User-Agent": "Mozilla/5.0", "Content-Type": "text/plain; charset=utf-8"})
    except Exception:
        return ""
    text = (text or "").strip()
    if text == "" or text[0] not in "{[":
        return ""
    try:
        out = json.loads(text)
    except Exception:
        return ""
    if not isinstance(out, dict):
        return ""
    code = clean_text(out.get("code"))
    if code != "" and code != "200":
        return ""
    play = clean_text(out.get("url"))
    if _looks_playable(play):
        return play
    return _pick_play_url(out)


def _fetch_second_play_url(defn, token, payload):
    target = clean_text(payload.get("url"))
    if not re.match(r"^https?://", target, re.I):
        return ""
    headers = dict(parse_header_text(payload.get("headers") or payload.get("header") or ""))
    body = payload.get("body")
    use_get = clean_text(payload.get("get")) == "1" or not isinstance(body, str) or body.strip() == ""
    try:
        raw = _request_text(not use_get, target, "" if use_get else body, headers)
    except Exception:
        return ""
    text = (raw or "").strip()
    if text == "" or text[0] not in "{[":
        return ""
    try:
        obj = json.loads(text)
    except Exception:
        return ""
    if not isinstance(obj, dict):
        return ""
    data_field = obj.get("data")
    if isinstance(data_field, str) and not _looks_playable(clean_text(obj.get("url"))):
        if obj.get("errcode") is not None:
            return _decode_madou(defn, token, target, obj)
    return _pick_play_url(obj)


def ensure_video_ext(address, payload):
    # 部分解析线路（如牛牛短剧 djzy 返回 type=keymp4）给的是无扩展名的直链，
    # 播放器按扩展名识别视频格式会判为不可播放；补一个 ext 参数不影响源站响应。
    # keymp4 是 CENC 加密流，交给解码代理并保留密钥，不能再触发二次抓取。
    kind = clean_text((payload or {}).get("type")).lower()
    if kind == "keymp4":
        return address
    if re.search(r"\.(m3u8|mp4|flv|mkv|avi|ts|mov|webm)(?:$|[?#])", address, re.I):
        return address
    if kind in ("mp4", "video") or address.rstrip("/").endswith("/"):
        return address + ("&" if "?" in address else "?") + "ext=.mp4"
    return address


PLAY_URL_PROBE_TIMEOUT = 2.2   # 单次探测超时（留出余量，确保整体不超 3 秒）
PLAY_URL_PROBE_BUDGET = 3.0    # 整体预检硬上限：不超过 3 秒
_PLAY_PROBE_CACHE = {}


def probe_play_url(url, headers=None):
    """播放前快检线路是否可用，总耗时不超过 3 秒。
    超时/连接失败/HTTP 错误/不是有效 m3u8 时抛错，AVBox 会误判为解析失败并自动切下一条线路。"""
    text = clean_text(url)
    if not re.match(r"^https?://", text, re.I):
        return True
    if text.startswith("http://127.0.0.1") or text.startswith("http://localhost"):
        return True
    now = time.time()
    cached = _PLAY_PROBE_CACHE.get(text)
    if cached is not None and now < cached[0]:
        if cached[1] == "":
            return True
        raise Exception(cached[1])
    is_m3u8 = ".m3u8" in text.lower()
    hdrs = {"User-Agent": COVER_UA_DEFAULT, "Range": "bytes=0-1023"}
    if isinstance(headers, dict):
        for k, v in headers.items():
            if v:
                hdrs[str(k)] = str(v)
    started_at = time.time()
    status = 0
    body = b""
    fail = ""
    try:
        if _HAS_REQUESTS:
            resp = requests.get(text, headers=hdrs, timeout=PLAY_URL_PROBE_TIMEOUT, stream=True, allow_redirects=True)
            status = resp.status_code
            try:
                if is_m3u8:
                    body = next(resp.iter_content(256), b"") or b""
            finally:
                resp.close()
        else:
            req = urllib.request.Request(text, headers=hdrs)
            with urllib.request.urlopen(req, timeout=PLAY_URL_PROBE_TIMEOUT) as resp:
                status = getattr(resp, "status", 200)
                if is_m3u8:
                    body = resp.read(256)
    except Exception:
        fail = "牛牛视频该线路连接失败或超时"
    if fail == "":
        if status >= 400 or status == 0:
            fail = "牛牛视频该线路返回异常(%d)" % status
        elif is_m3u8 and not body.lstrip().startswith(b"#EXTM3U"):
            fail = "牛牛视频该线路返回的不是有效播放地址"
    if time.time() - started_at > PLAY_URL_PROBE_BUDGET:
        fail = "牛牛视频该线路检测超时"
    _PLAY_PROBE_CACHE[text] = (now + 120, fail)
    if len(_PLAY_PROBE_CACHE) > 200:
        for old in sorted(_PLAY_PROBE_CACHE, key=lambda k: _PLAY_PROBE_CACHE[k][0])[:80]:
            _PLAY_PROBE_CACHE.pop(old, None)
    if fail != "":
        raise Exception(fail)
    return True


def parse_token_line_meta(player_id, token):
    """返回解析结果及 CENC 元数据（key/type），供短剧解密代理使用。"""
    defn = PARSER_DEFS.get(player_id)
    if not defn:
        raise Exception("牛牛视频暂不支持该播放线路")
    relative = defn["path"] + token
    try:
        body = _request_text(False, defn["base"] + relative, "", {"User-Agent": "Mozilla/5.0"})
    except Exception:
        raise Exception("牛牛视频解析线路请求失败")
    raw = (body or "").strip()
    if raw == "":
        raise Exception("牛牛视频解析线路返回空数据")
    text = raw
    if raw[0] not in "{[" :
        key_text = relative[:16].ljust(16, "0")
        try:
            ciphertext = base64.b64decode(raw)
        except Exception:
            raise Exception("牛牛视频解析线路返回了无法识别的内容")
        text = decode_ecb(key_text, ciphertext)
    try:
        payload = json.loads(text)
    except Exception:
        raise Exception("牛牛视频解析线路返回内容无法解析")
    if not isinstance(payload, dict):
        raise Exception("牛牛视频解析线路返回内容无效")
    code = clean_text(payload.get("code"))
    if code != "200":
        raise Exception("牛牛视频解析线路返回：" + (clean_text(payload.get("msg")) or "解析未完成"))
    kind = clean_text(payload.get("type")).lower()
    address = clean_text(payload.get("url"))
    headers_text = payload.get("headers") or payload.get("header") or ""
    if kind != "keymp4" and not _looks_playable(address) and re.match(r"^https?://", address, re.I):
        second = _fetch_second_play_url(defn, token, payload)
        if second != "":
            address = second
            headers_text = ""
    if not re.match(r"^https?://", address, re.I):
        raise Exception("牛牛视频解析线路未返回有效播放地址")
    address = fix_play_host(address)
    address = ensure_video_ext(address, payload)
    headers = parse_header_text(headers_text)
    key_text = clean_text(payload.get("key"))
    if kind == "keymp4" and not re.fullmatch(r"[0-9a-fA-F]{32}", key_text):
        raise Exception("牛牛视频短剧密钥无效")
    return {
        "url": address,
        "referer": headers.get("referer", ""),
        "userAgent": headers.get("user-agent", ""),
        "cencKey": key_text if kind == "keymp4" else "",
        "type": kind,
    }


def parse_token_line(player_id, token):
    meta = parse_token_line_meta(player_id, token)
    return {
        "url": meta["url"],
        "referer": meta["referer"],
        "userAgent": meta["userAgent"],
    }


def parse_token_line(player_id, token):
    defn = PARSER_DEFS.get(player_id)
    if not defn:
        raise Exception("牛牛视频暂不支持该播放线路")
    relative = defn["path"] + token
    try:
        body = _request_text(False, defn["base"] + relative, "", {"User-Agent": "Mozilla/5.0"})
    except Exception:
        raise Exception("牛牛视频解析线路请求失败")
    raw = (body or "").strip()
    if raw == "":
        raise Exception("牛牛视频解析线路返回空数据")
    text = raw
    if raw[0] not in "{[" :
        key_text = relative[:16].ljust(16, "0")
        try:
            ciphertext = base64.b64decode(raw)
        except Exception:
            raise Exception("牛牛视频解析线路返回了无法识别的内容")
        text = decode_ecb(key_text, ciphertext)
    try:
        payload = json.loads(text)
    except Exception:
        raise Exception("牛牛视频解析线路返回内容无法解析")
    if not isinstance(payload, dict):
        raise Exception("牛牛视频解析线路返回内容无效")
    code = clean_text(payload.get("code"))
    if code != "200":
        raise Exception("牛牛视频解析线路返回：" + (clean_text(payload.get("msg")) or "解析未完成"))
    address = clean_text(payload.get("url"))
    headers_text = payload.get("headers") or payload.get("header") or ""
    if not _looks_playable(address) and re.match(r"^https?://", address, re.I):
        second = _fetch_second_play_url(defn, token, payload)
        if second != "":
            address = second
            headers_text = ""
    if not re.match(r"^https?://", address, re.I):
        raise Exception("牛牛视频解析线路未返回有效播放地址")
    address = fix_play_host(address)
    address = ensure_video_ext(address, payload)
    headers = parse_header_text(headers_text)
    return {
        "url": address,
        "referer": headers.get("referer", ""),
        "userAgent": headers.get("user-agent", ""),
    }


def all_lines(data):
    lines = []
    sources = data.get("sources") if isinstance(data, dict) else None
    if not isinstance(sources, list):
        sources = []
    for source in sources:
        if not isinstance(source, dict):
            continue
        episodes = []
        raw_eps = source.get("episodes")
        if isinstance(raw_eps, list):
            for ep in raw_eps:
                if isinstance(ep, dict) and isinstance(ep.get("url"), str) and ep.get("url").strip() != "":
                    episodes.append(ep)
        if not episodes:
            continue
        player_id = clean_text(source.get("player_id"))
        first_url = episodes[0]["url"].strip()
        is_direct = bool(re.match(r"^https?://", first_url, re.I))
        lines.append({
            "playerId": player_id,
            "name": LINE_NAMES.get(player_id, player_id),
            "direct": is_direct,
            "supported": is_direct or (player_id in PARSER_DEFS),
            "episodes": episodes,
        })
    return lines


# 已知不可用的线路（接口返回“视频不存在或不可播放”），优先让播放器尝试其他线路。
DEAD_PLAYER_IDS = {"nnzy9"}


def playable_lines(data):
    lines = all_lines(data)
    # 保留所有可用线路，方便 AVBox 换线路；直链优先，失效线路排最后。
    supported = [line for line in lines if line["supported"]]
    if not supported:
        return []
    supported.sort(key=lambda line: (0 if line["direct"] else 1, 1 if line["playerId"] in DEAD_PLAYER_IDS else 0))
    return supported


def chapter_title(episode, index):
    title = clean_text(episode.get("name") if isinstance(episode, dict) else "")
    return title if title != "" else "第" + str(index) + "集"


def tid_to_category(tid):
    raw = "" if tid is None else str(tid).strip()
    if raw in ("", "0"):
        return ""
    if raw in _CATEGORY_ID_SET:
        return raw
    if raw.startswith(TAG_PREFIX):
        cid = category_id_of(raw[len(TAG_PREFIX):].strip())
        if cid == "":
            raise Exception("牛牛视频没有分类 " + raw)
        return cid
    if category_name_of(raw) != "":
        return raw
    raise Exception("牛牛视频没有分类 " + raw)


# ---------------- TVBox 爬虫入口 ----------------

class Spider(_BaseSpider):
    def __init__(self):
        try:
            _BaseSpider.__init__(self)
        except Exception:
            pass
        self.homePage = []
        self.extend = ""

    def getName(self):
        return "牛牛视频"

    def init(self, extend=""):
        self.extend = extend or ""

    def homeContent(self, filter=False):
        classes = [{"type_id": c["id"], "type_name": c["name"]} for c in CATEGORY_DEFS]
        return {"class": classes, "filters": {}, "list": []}

    def homeVideoContent(self):
        return {"list": []}

    def categoryContent(self, tid, pg, filter, extend):
        page_number = parse_positive_int(pg, 1)
        category = tid_to_category(tid)
        data = list_page(page_number, category, "")
        items = [to_item(d) for d in data["items"]]
        result = {
            "page": page_number,
            "pagecount": page_number + 1 if data["hasMore"] else page_number,
            "limit": PAGE_SIZE,
            "total": (page_number - 1) * PAGE_SIZE + len(items),
            "list": items,
        }
        return result

    def detailContent(self, ids):
        raw = ids[0] if isinstance(ids, list) and ids else ids
        text = ("" if raw is None else str(raw)).strip()
        if ":" in text:
            text = text.split(":")[-1].strip()
        if not re.fullmatch(r"\d+", text):
            raise Exception("牛牛视频视频 ID 无效")
        source_id = text
        data = detail_data(source_id)
        drama = drama_of(data, category_name_of(data.get("type_id")))
        if drama is None:
            raise Exception("牛牛视频视频资料不完整")
        lines = playable_lines(data)
        if not lines:
            raise Exception("牛牛视频该视频暂无可播放线路")
        play_from = []
        play_urls = []
        used_flags = set()
        for line in lines:
            flag = line["name"] or "线路"
            if flag in used_flags:
                flag = flag + "-" + line["playerId"]
            if flag in used_flags:
                continue
            used_flags.add(flag)
            episodes = []
            for index, ep in enumerate(line["episodes"]):
                title = chapter_title(ep, index + 1)
                title = title.replace("$", " ").replace("#", " ")
                token = ep["url"].strip()
                eid = line["playerId"] + "|" + str(index + 1) + "|" + token
                episodes.append(title + "$" + eid)
            if episodes:
                play_from.append(flag)
                play_urls.append("#".join(episodes))
        if not play_from:
            raise Exception("牛牛视频该视频暂无可播放线路")
        item = to_item(drama)
        item["vod_id"] = source_id
        item["vod_play_from"] = "$$$".join(play_from)
        item["vod_play_url"] = "$$$".join(play_urls)
        return {"list": [item]}

    def searchContent(self, key, quick=True, pg="1"):
        keyword = clean_text(key)
        page_number = parse_positive_int(pg, 1)
        if keyword == "":
            return {"page": 1, "pagecount": 0, "limit": PAGE_SIZE, "total": 0, "list": []}
        data = list_page(page_number, "", keyword)
        items = [to_item(d) for d in data["items"]]
        result = {
            "page": page_number,
            "pagecount": page_number + 1 if data["hasMore"] else page_number,
            "limit": PAGE_SIZE,
            "total": len(items),
            "list": items,
        }
        return result

    def playerContent(self, flag, id, vipFlags=None):
        parts = str(id).split("|", 2)
        if len(parts) != 3:
            return {"parse": 0, "playUrl": "", "url": "", "header": {}}
        player_id = parts[0].strip()
        token = parts[2].strip()
        headers = {}
        url = ""
        if re.match(r"^https?://", token, re.I):
            url = fix_play_host(token)
        else:
            parsed = parse_token_line_meta(player_id, token)
            url = parsed["url"]
            if parsed.get("cencKey"):
                port = _ensure_cover_server()
                if port > 0:
                    token = base64.urlsafe_b64encode(url.encode("utf-8")).decode("ascii").rstrip("=")
                    url = "http://127.0.0.1:%d/niuniu/decrypt.mp4?u=%s&k=%s" % (port, token, parsed["cencKey"])
            if parsed["referer"]:
                headers["Referer"] = parsed["referer"]
            if parsed["userAgent"]:
                headers["User-Agent"] = parsed["userAgent"]
        probe_play_url(url, headers)
        result = {
            "parse": 0,
            "playUrl": "",
            "url": url,
            "header": headers,
        }
        return result

    def isVideoFormat(self, url):
        text = str(url or "").strip()
        if "niuniu/decrypt" in text:
            return True
        if re.search(r"\.(m3u8|mp4|flv|mkv|avi|ts|mov|webm)(?:$|[?#])", text, re.I):
            return True
        return bool(re.search(r"ext=\.(?:m3u8|mp4|flv)", text, re.I))

    def manualVideoCheck(self):
        return False

    def destroy(self):
        server = _COVER_SERVER.get("server")
        if server is not None:
            try:
                server.shutdown()
                server.server_close()
            except Exception:
                pass
            _COVER_SERVER["server"] = None
            _COVER_SERVER["port"] = 0


# ---------------- 模块级入口（兼容直接按函数调用的 TVBox Python 加载器） ----------------

_SPIDER = Spider()


def getName():
    return _SPIDER.getName()


def init(extend=""):
    return _SPIDER.init(extend)


def homeContent(filter=False):
    return _SPIDER.homeContent(filter)


def homeVideoContent():
    return _SPIDER.homeVideoContent()


def categoryContent(tid, pg, filter, extend):
    return _SPIDER.categoryContent(tid, pg, filter, extend)


def detailContent(ids):
    return _SPIDER.detailContent(ids)


def searchContent(key, quick=True, pg="1"):
    return _SPIDER.searchContent(key, quick, pg)


def playerContent(flag, id, vipFlags=None):
    return _SPIDER.playerContent(flag, id, vipFlags)


def isVideoFormat(url):
    return _SPIDER.isVideoFormat(url)


def manualVideoCheck():
    return _SPIDER.manualVideoCheck()


def destroy():
    return _SPIDER.destroy()
