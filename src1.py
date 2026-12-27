# coding=utf-8
"""
好色先生 Spider（新接口版）

旧接口（cloudfront）已经 502，这里改用站点当前的新接口：
  - 接口域名从 /api/app/config 的 ApiLineConfig 获取，带备用域名
  - 请求体 AES-CBC + HMAC 签名，响应 AES-CBC (+gzip)
  - 设备访客登录自动取 token，失效自动重登
  - 游客账号每日只有 1 部免费完整观影，用完后全站只剩 10 秒试看：
    脚本会维护一个游客账号池（解滑块验证码自动注册新游客），额度用完
    自动换号，保证每部片都拿到完整地址；「会员专属」片自动尝试用观影券解锁
  - 视频 / 分片 / 封面解密后经本地代理输出
"""

import base64
import gzip
import hashlib
import hmac
import json
import os
import re
import struct
import time
import uuid
import zlib
from urllib.parse import quote, unquote, urljoin

import requests
from Crypto.Cipher import AES
from Crypto.Util.Padding import pad, unpad

from base.spider import Spider as BaseSpider

try:
    import urllib3

    urllib3.disable_warnings()
except Exception:
    pass

# ---------------------------------------------------------------------------
# 新接口协议常量
# ---------------------------------------------------------------------------
_NL = 'dHUoebEOJna8i3P9VB+uxpZfL651QYSvzRDI7k2Kqlgc/MrCGhTwXA4y0WNtjmsF'
_EF = '1pYru4iTp265VxhX6y69BoVw3AnTpI3u3y33iplCVkQ-'
_OH = 'i4JyLunkPZVGLw6k3ZLhLIn7i4iX6up232eyLIRIPZV-'

_VERSION = '1.6.116'
_PLATFORM = 5
_DEFAULT_HOSTS = [
    'https://api.cfline003.xyz',
    'https://api.cfline004.xyz',
    'https://reg.lbsline002.xyz',
    'https://reg.spline003.xyz',
    'https://reg.spline006.xyz',
    'https://reg.spline004.xyz',
    'https://reg.cfline003.xyz',
]
_DEFAULT_CDN = 'https://ws.htuow.cn'

# 媒体解密密钥
_N0_KEY = bytes.fromhex('4f0b6c1208c4ae75d1c0ea35a1f510da')
_R0_KEY = b'5014d3bx85664bda5014d3bx85664bda'
_R0_CTR = b'xmlad6253uhbvb7a'
_V0_KEY = b'r4p1dK3y!@#xO9Lm'


def _vl(e, t):
    """还原协议里那套自定义 base64 解码。"""
    n = e + '-'
    s = re.sub(r'[^A-Za-z0-9+/\-]', '', t)
    out = []
    a = 0
    L = len(s)
    while a < L:
        r = n.find(s[a]) if a < L else -1
        a += 1
        l = n.find(s[a]) if a < L else -1
        a += 1
        c = n.find(s[a]) if a < L else -1
        a += 1
        u = n.find(s[a]) if a < L else -1
        a += 1
        f = ((r << 2) | (l >> 4)) & 0xFF
        d = (((l & 15) << 4) | (c >> 2)) & 0xFF
        v = (((c & 3) << 6) | u) & 0xFF
        out.append(chr(f))
        if c not in (64, -1):
            out.append(chr(d))
        if u not in (64, -1):
            out.append(chr(v))
    return ''.join(out)


_AES_KEY = _vl(_NL, _EF).encode('utf-8')
_SIGN_RAND = _vl(_NL, _OH)


def _n0(data):
    """AES-CBC 块链式解密（/through/ 路径）。"""
    t = bytes(data)
    if not t or len(t) % 16:
        return t
    blocks = len(t) // 16
    last = t[-16:]
    r = bytes(16 ^ b for b in last)
    zero = bytes(16)
    c = AES.new(_N0_KEY, AES.MODE_CBC, zero).encrypt(r)[:16]
    f = bytearray(unpad(AES.new(_N0_KEY, AES.MODE_CBC, zero).decrypt(t + c), 16))
    for v in range(1, blocks):
        m = v * 16
        prev = t[m - 16:m]
        for b in range(16):
            f[m + b] ^= prev[b]
    d = f[-1]
    if 1 <= d <= 16:
        return bytes(f[:len(f) - d])
    return bytes(f)


def _r0(data):
    """AES-CTR 解密（/pass/ 路径，封面图等）。"""
    c = AES.new(_R0_KEY, AES.MODE_CTR, nonce=b'', initial_value=_R0_CTR)
    return c.decrypt(bytes(data))


def _v0(data):
    """XOR 解密（/rapid/ 路径）。"""
    n = bytearray(data)
    k = _V0_KEY
    s = len(k)
    for i in range(len(n)):
        n[i] ^= k[i % s]
    return bytes(n)


def _dur(seconds):
    try:
        sec = int(seconds or 0)
        if sec <= 0:
            return ''
        if sec >= 3600:
            return '%d:%02d:%02d' % (sec // 3600, sec % 3600 // 60, sec % 60)
        return '%02d:%02d' % (sec // 60, sec % 60)
    except Exception:
        return ''


# ---------------------------------------------------------------------------
# 游客账号池（额度用完自动换号） & 滑块验证码
# ---------------------------------------------------------------------------
_STATE_FILE = ''


def _state_file():
    """账号池落盘位置（重启后还能接着用，避免重复注册）。"""
    global _STATE_FILE
    if _STATE_FILE:
        return _STATE_FILE
    cands = []
    try:
        cands.append(os.path.join(os.path.dirname(os.path.abspath(__file__)), '.hsxs_accounts.json'))
    except Exception:
        pass
    try:
        import tempfile
        cands.append(os.path.join(tempfile.gettempdir(), 'hsxs_accounts.json'))
    except Exception:
        pass
    try:
        cands.append(os.path.join(os.path.expanduser('~'), '.hsxs_accounts.json'))
    except Exception:
        pass
    cands.append('hsxs_accounts.json')
    for c in cands:
        try:
            if os.path.exists(c):
                _STATE_FILE = c
                return c
            with open(c, 'a', encoding='utf-8'):
                pass
            _STATE_FILE = c
            return c
        except Exception:
            continue
    _STATE_FILE = cands[-1]
    return _STATE_FILE


def _decode_png_rgb(data):
    """极简 PNG 解码（8bit RGB/RGBA、非隔行），返回 (w, h, bpp, pixels)。"""
    try:
        if not data or data[:8] != b'\x89PNG\r\n\x1a\n':
            return None
        pos = 8
        idat = []
        w = h = bd = ct = 0
        while pos + 8 <= len(data):
            ln = struct.unpack('>I', data[pos:pos + 4])[0]
            typ = data[pos + 4:pos + 8]
            chunk = data[pos + 8:pos + 8 + ln]
            pos += 12 + ln
            if typ == b'IHDR':
                w, h, bd, ct, _, _, il = struct.unpack('>IIBBBBB', chunk[:13])
            elif typ == b'IDAT':
                idat.append(chunk)
            elif typ == b'IEND':
                break
        if bd != 8 or ct not in (2, 6) or not w or not h or not idat:
            return None
        bpp = 3 if ct == 2 else 4
        raw = zlib.decompress(b''.join(idat))
        stride = w * bpp
        out = bytearray(h * stride)
        prev = bytearray(stride)
        p = 0
        for y in range(h):
            f = raw[p]
            p += 1
            line = bytearray(raw[p:p + stride])
            p += stride
            if f == 1:
                for i in range(bpp, stride):
                    line[i] = (line[i] + line[i - bpp]) & 255
            elif f == 2:
                for i in range(stride):
                    line[i] = (line[i] + prev[i]) & 255
            elif f == 3:
                for i in range(stride):
                    a = line[i - bpp] if i >= bpp else 0
                    line[i] = (line[i] + ((a + prev[i]) >> 1)) & 255
            elif f == 4:
                for i in range(stride):
                    a = line[i - bpp] if i >= bpp else 0
                    b = prev[i]
                    c = prev[i - bpp] if i >= bpp else 0
                    pa = abs(b - c)
                    pb = abs(a - c)
                    pc = abs(a + b - 2 * c)
                    pr = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                    line[i] = (line[i] + pr) & 255
            out[y * stride:(y + 1) * stride] = line
            prev = line
        return w, h, bpp, out
    except Exception:
        return None


def _solve_slider(d):
    """滑块验证码：背景图里有个白框缺口，找到它的左边缘 x。"""
    try:
        dec = _decode_png_rgb(base64.b64decode(d.get('BgImage') or ''))
        if not dec:
            return None
        w, h, bpp, px = dec
        size = int(d.get('PieceSize') or 48)
        need = max(8, size - 6)
        for th in (170, 200, 140, 220):
            rows = []
            for y in range(h):
                cnt = 0
                base = y * w * bpp
                for x in range(w):
                    i = base + x * bpp
                    if px[i] > th and px[i + 1] > th and px[i + 2] > th:
                        cnt += 1
                if cnt >= need:
                    rows.append(y)
            if len(rows) < 2:
                continue
            cols = []
            for x in range(w):
                cnt = 0
                for y in range(h):
                    i = (y * w + x) * bpp
                    if px[i] > th and px[i + 1] > th and px[i + 2] > th:
                        cnt += 1
                if cnt >= need:
                    cols.append(x)
            if len(cols) < 2:
                continue
            if abs((rows[-1] - rows[0]) - (size - 1)) <= 2 and abs((cols[-1] - cols[0]) - (size - 1)) <= 2:
                return cols[0]
        return None
    except Exception:
        return None


class Spider(BaseSpider):
    def __init__(self):
        self.extend = ''
        self.session = requests.Session()
        self.hosts = list(_DEFAULT_HOSTS)
        self._host_i = 0
        self.host = self.hosts[0]
        self.device = str(uuid.uuid4())
        self.token = ''
        self.token_ts = 0
        self.uid = ''
        self.accounts = []
        self.cdns = [_DEFAULT_CDN]
        self._cfg = None
        self._tag_groups_cache = None
        self._classes_cache = None
        self._filters_cache = None
        self._load_accounts()

    # ------------------------------------------------------------------
    # 基础
    # ------------------------------------------------------------------
    def getName(self):
        return '好色先生'

    def getDependence(self):
        return []

    def setExtendInfo(self, extend):
        self.extend = extend or ''
        try:
            cfg = json.loads(extend) if isinstance(extend, str) and extend.strip().startswith('{') else {}
            if cfg.get('api'):
                host = str(cfg['api']).rstrip('/')
                self.hosts = [host] + [h for h in self.hosts if h != host]
                self._host_i = 0
                self.host = host
        except Exception:
            pass

    def init(self, extend=''):
        self.setExtendInfo(extend)

    def _log(self, obj):
        try:
            self.log(obj)
        except Exception:
            pass

    # ------------------------------------------------------------------
    # 协议层
    # ------------------------------------------------------------------
    def _enc_body(self, obj):
        raw = json.dumps(obj, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
        if len(raw) > 256:
            raw = gzip.compress(raw)
        iv12 = os.urandom(12)
        tag = hmac.new(_AES_KEY, iv12 + b'\x03', hashlib.sha256).digest()[:4]
        iv = iv12 + tag
        ct = AES.new(_AES_KEY, AES.MODE_CBC, iv).encrypt(pad(raw, 16))
        return base64.b64encode(iv + ct).decode('ascii')

    def _dec_body(self, content):
        content = bytes(content)
        pt = AES.new(_AES_KEY, AES.MODE_CBC, content[:16]).decrypt(content[16:])
        pt = unpad(pt, 16)
        if pt[:2] == b'\x1f\x8b':
            pt = gzip.decompress(pt)
        return json.loads(pt.decode('utf-8', 'ignore'))

    def _next_host(self):
        self._host_i = (self._host_i + 1) % len(self.hosts)
        self.host = self.hosts[self._host_i]

    def _send(self, path, params=None, with_token=True):
        pstr = json.dumps(params or {}, ensure_ascii=False, separators=(',', ':'))
        rnd = os.urandom(8).hex()
        ts = str(int(time.time() * 1000))
        sig = hashlib.md5(
            (rnd + self.device + str(_PLATFORM) + ts + _VERSION + pstr + _SIGN_RAND).encode('utf-8')
        ).hexdigest()
        body = {
            'A': 'hsxs',
            'R': rnd,
            'D': self.device,
            'F': _PLATFORM,
            'T': ts,
            'V': _VERSION,
            'P': pstr,
            'N': self.device,
            'C': '',
            'S': sig,
            'H': 2,
            'K': self.token if with_token else '',
            'E': 3,
        }
        data = self._enc_body(body)
        headers = {
            'User-Agent': 'Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36',
            'Content-Type': 'text/plain;charset=UTF-8',
        }
        last = None
        for _ in range(len(self.hosts)):
            try:
                r = self.session.post(self.host + path, data=data, headers=headers,
                                      timeout=20, verify=False)
                if r.status_code >= 500:
                    last = 'HTTP %s' % r.status_code
                    self._next_host()
                    continue
                if r.status_code >= 400:
                    last = 'HTTP %s' % r.status_code
                    break
                return self._dec_body(r.content)
            except Exception as e:
                last = repr(e)
                self._next_host()
        self._log({'action': '请求失败', 'path': path, 'error': str(last)[:120]})
        return None

    # ------------------------------------------------------------------
    # 游客账号池：游客每天只能免费看 1 部完整片，用完后全是 10 秒试看
    # ------------------------------------------------------------------
    def _today(self):
        return time.strftime('%Y-%m-%d')

    def _load_accounts(self):
        try:
            with open(_state_file(), 'r', encoding='utf-8') as f:
                arr = json.load(f)
            if isinstance(arr, list):
                self.accounts = [a for a in arr if isinstance(a, dict) and a.get('d')]
        except Exception:
            self.accounts = []
        today = self._today()
        pick = None
        for a in self.accounts:
            if a.get('day') != today:
                pick = a
                break
        if pick is not None:
            self.device = pick.get('d') or self.device
            self.token = pick.get('t') or ''
            self.uid = pick.get('u') or ''
            self.token_ts = time.time()

    def _save_accounts(self):
        try:
            arr = []
            for a in self.accounts[-60:]:
                arr.append({'d': a.get('d', ''), 't': a.get('t', ''),
                            'u': a.get('u', ''), 'day': a.get('day', '')})
            with open(_state_file(), 'w', encoding='utf-8') as f:
                json.dump(arr, f, ensure_ascii=False)
        except Exception:
            pass

    def _remember_current(self):
        for a in self.accounts:
            if a.get('d') == self.device:
                a['t'] = self.token
                a['u'] = self.uid
                return
        self.accounts.append({'d': self.device, 't': self.token,
                              'u': self.uid, 'day': ''})

    def _mark_used(self):
        """把这个账号记成「今天额度已经用完」。"""
        today = self._today()
        for a in self.accounts:
            if a.get('d') == self.device:
                a['day'] = today
                a['t'] = self.token
                a['u'] = self.uid
                break
        else:
            self.accounts.append({'d': self.device, 't': self.token,
                                  'u': self.uid, 'day': today})
        self._save_accounts()

    def _register_account(self):
        """解滑块验证码注册一个新游客账号（新设备当天有 1 次免费完整观影）。"""
        for _ in range(5):
            self.device = str(uuid.uuid4())
            self.token = ''
            self.uid = ''
            obj = self._send('/api/captcha/slider/create', {}, with_token=False)
            d = obj.get('d') if isinstance(obj, dict) else None
            if not isinstance(d, dict):
                continue
            x = _solve_slider(d)
            if x is None:
                continue
            rr = self._send('/api/device/auth', {
                'ShareCode': '', 'CaptchaId': d.get('CaptchaId') or '',
                'CaptchaX': int(x)}, with_token=False)
            dd = rr.get('d') if isinstance(rr, dict) else None
            if isinstance(dd, dict) and dd.get('Token'):
                self.token = dd.get('Token') or ''
                self.token_ts = time.time()
                self.uid = str(dd.get('UserId') or '')
                self._remember_current()
                self._save_accounts()
                return True
        return False

    def _next_spare(self):
        """账号池里找一个今天还没用过免费额度的账号。"""
        today = self._today()
        for a in self.accounts:
            if not a.get('d') or a.get('d') == self.device:
                continue
            if a.get('day') != today:
                self.device = a['d']
                self.token = a.get('t') or ''
                self.uid = a.get('u') or ''
                self.token_ts = time.time()
                return True
        return False

    def _switch_account(self):
        if self._next_spare():
            return True
        return self._register_account()

    def _use_ticket(self, vid_num):
        """会员专属片：账号里有观影券就自动用一张解锁。"""
        info = self._call('/api/user/info/get', {})
        try:
            n = int((info or {}).get('WatchTicket') or 0)
        except Exception:
            n = 0
        if n <= 0:
            return False
        r = self._call('/api/video/ticket/use', {'VideoId': int(vid_num)})
        return bool(isinstance(r, dict) and r.get('Success'))

    def _auth(self, force=False):
        if self.token and not force and time.time() - self.token_ts < 3600:
            return True
        # 已注册过的设备：不带验证码重登就能拿回 token
        if self.device:
            obj = self._send('/api/device/auth',
                             {'ShareCode': '', 'CaptchaId': '', 'CaptchaX': 0},
                             with_token=False)
            d = obj.get('d') if isinstance(obj, dict) else None
            tok = d.get('Token') if isinstance(d, dict) else ''
            if tok:
                self.token = tok
                self.token_ts = time.time()
                self.uid = str(d.get('UserId') or self.uid or '')
                self._remember_current()
                self._save_accounts()
                return True
        # 新设备：要过滑块验证码
        return self._register_account()

    def _call(self, path, params=None, retry=True):
        if not self.token:
            self._auth()
        obj = self._send(path, params or {}, True)
        if not isinstance(obj, dict):
            return None
        if obj.get('c') in (100002, 100003) and retry:
            if self._auth(force=True):
                obj = self._send(path, params or {}, True) or {}
        if obj.get('c') != 0:
            self._log({'action': '接口异常', 'path': path, 'code': obj.get('c')})
            return None
        return obj.get('d')

    # ------------------------------------------------------------------
    # 配置 / 分类
    # ------------------------------------------------------------------
    def _config(self):
        if self._cfg is None:
            d = self._call('/api/app/config', {'ClientApiHost': ''})
            self._cfg = d if isinstance(d, dict) else {}
            self._apply_config()
        return self._cfg

    def _apply_config(self):
        cfg = self._cfg or {}
        cdns = [c.get('CdnPrefix') for c in (cfg.get('CdnConfig') or []) if c.get('CdnPrefix')]
        if cdns:
            self.cdns = cdns
        lines = [x.get('Url') for x in (cfg.get('ApiLineConfig') or []) if x.get('Url')]
        if lines:
            cur = self.host
            mix = [cur] + [h for h in lines if h != cur]
            for h in self.hosts:
                if h not in mix:
                    mix.append(h)
            self.hosts = mix
            self._host_i = 0
            self.host = self.hosts[0]

    def _cdn(self):
        return (self.cdns[0] if self.cdns else _DEFAULT_CDN).rstrip('/')

    def _tabs(self):
        return self._config().get('TabConfig') or []

    def _tag_groups(self):
        if self._tag_groups_cache is None:
            d = self._call('/api/search/tag', {}) or {}
            self._tag_groups_cache = d.get('VideoGroup') or []
        return self._tag_groups_cache

    def _classes(self):
        if self._classes_cache is not None:
            return self._classes_cache
        out = []
        for t in self._tabs():
            if t.get('Id') is None:
                continue
            out.append({'type_name': t.get('Title') or '分类', 'type_id': 'tab:%s' % t.get('Id')})
        for i, g in enumerate(self._tag_groups()):
            out.append({'type_name': '🏷️ ' + (g.get('Title') or '标签'), 'type_id': 'tg:%d' % i})
        out.append({'type_name': '⭐ 女优榜', 'type_id': 'actors'})
        out.append({'type_name': '🏆 排行榜', 'type_id': 'rank'})
        self._classes_cache = out
        return out

    def _filters(self):
        if self._filters_cache is not None:
            return self._filters_cache
        fs = {}
        for i, g in enumerate(self._tag_groups()):
            vals = [{'n': '全部', 'v': ''}]
            for t in (g.get('Tags') or []):
                vals.append({'n': t.get('Name') or '', 'v': str(t.get('Id'))})
            fs['tg:%d' % i] = [{'key': 'tag', 'name': g.get('Title') or '标签', 'value': vals}]
        fs['rank'] = [
            {'key': 'period', 'name': '周期', 'value': [
                {'n': '日榜', 'v': 'daily'}, {'n': '周榜', 'v': 'weekly'}, {'n': '月榜', 'v': 'monthly'}]},
            {'key': 'sort', 'name': '排序', 'value': [
                {'n': '最多播放', 'v': 'play'}, {'n': '最多收藏', 'v': 'fav'}]},
            {'key': 'region', 'name': '地区', 'value': [
                {'n': '全部', 'v': ''}, {'n': '国产', 'v': 'china'},
                {'n': '日本', 'v': 'japan'}, {'n': '其他', 'v': 'other'}]},
        ]
        self._filters_cache = fs
        return fs

    # ------------------------------------------------------------------
    # 数据格式化
    # ------------------------------------------------------------------
    def _pic(self, path):
        path = str(path or '').strip()
        if not path:
            return ''
        url = path if path.startswith(('http://', 'https://')) else self._cdn() + path
        return self.getProxyUrl() + '&mode=img&url=' + quote(url, safe='')

    def _fmt_video(self, it):
        try:
            if not isinstance(it, dict):
                return None
            vid = it.get('Id')
            if not vid:
                arg = (it.get('Click') or {}).get('Arg') or {}
                if isinstance(arg, dict):
                    vid = arg.get('VideoId')
            if not vid:
                return None
            title = str(it.get('Title') or it.get('title') or '').strip()
            if not title:
                return None
            cover = str(it.get('CoverPath') or it.get('cover') or '')
            remark = _dur(it.get('Duration'))
            look = it.get('LookNum')
            if look:
                remark = (remark + ' · ' if remark else '') + '👁' + str(look)
            return {
                'vod_id': 'v@@%s' % vid,
                'vod_name': title,
                'vod_pic': self._pic(cover),
                'vod_remarks': remark,
            }
        except Exception:
            return None

    def _fmt_actor(self, a):
        try:
            if not isinstance(a, dict):
                return None
            aid = a.get('Id')
            name = str(a.get('Name') or '').strip()
            if not aid or not name:
                return None
            cover = a.get('IconPath') or a.get('Avatar') or ''
            num = a.get('VideoNum')
            return {
                'vod_id': 'a@@%s' % aid,
                'vod_name': name,
                'vod_pic': self._pic(cover),
                'vod_remarks': ('%s 部' % num) if num else '',
            }
        except Exception:
            return None

    def _page_result(self, items, page, total=0, pagecount=None):
        total = int(total or 0)
        if pagecount is None:
            if total:
                pagecount = max(1, (total + 19) // 20)
            else:
                pagecount = page + (1 if len(items) >= 20 else 0)
            if pagecount < page:
                pagecount = page
        return {
            'list': items,
            'page': page,
            'pagecount': pagecount,
            'limit': 20,
            'total': total or len(items),
        }

    def _flatten_tab(self, d):
        out, seen = [], set()
        for blk in (d.get('List') or []):
            if not isinstance(blk, dict):
                continue
            for it in (blk.get('Items') or []):
                if not isinstance(it, dict):
                    continue
                item = None
                if it.get('CoverPath') and it.get('Title'):
                    item = self._fmt_video(it)
                elif it.get('IconPath') and it.get('Name'):
                    item = self._fmt_actor(it)
                if item and item['vod_id'] not in seen:
                    seen.add(item['vod_id'])
                    out.append(item)
        return out

    # ------------------------------------------------------------------
    # Spider 接口
    # ------------------------------------------------------------------
    def homeContent(self, filter=False):
        return {'class': self._classes(), 'filters': self._filters()}

    def getHomeContent(self, filter=False):
        return self.homeContent(filter)

    def homeVideoContent(self):
        date = time.strftime('%Y-%m-%d', time.gmtime(time.time() + 8 * 3600))
        d = self._call('/api/main/recent/v2/list', {
            'Date': date, 'Region': '', 'Start': 0, 'Limit': 20}) or {}
        rows = d.get('List') or []
        return {'list': [x for x in (self._fmt_video(r) for r in rows) if x]}

    def categoryContent(self, tid, pg, filter=False, extend=None):
        try:
            page = max(1, int(pg or 1))
        except Exception:
            page = 1
        if isinstance(extend, str):
            try:
                extend = json.loads(extend)
            except Exception:
                extend = {}
        extend = extend or {}
        tid = str(tid or '')

        if tid.startswith('tab:'):
            tab_id = tid.split(':', 1)[1]
            if tab_id == '45':  # 最新：按日期分页
                date = time.strftime('%Y-%m-%d', time.gmtime(time.time() + 8 * 3600))
                d = self._call('/api/main/recent/v2/list', {
                    'Date': date, 'Region': '', 'Start': (page - 1) * 20, 'Limit': 20}) or {}
                rows = d.get('List') or []
                items = [x for x in (self._fmt_video(r) for r in rows) if x]
                return self._page_result(items, page, d.get('Total') or 0)
            if page > 1:
                return {'list': [], 'page': page, 'pagecount': page, 'limit': 20, 'total': 0}
            try:
                tab_num = int(tab_id)
            except Exception:
                return {'list': [], 'page': page, 'pagecount': page, 'limit': 20, 'total': 0}
            d = self._call('/api/main/tab/detail', {'Id': tab_num}) or {}
            items = self._flatten_tab(d)
            return self._page_result(items, 1, len(items), pagecount=1)

        if tid.startswith('tg:'):
            try:
                gi = int(tid.split(':', 1)[1])
            except Exception:
                gi = -1
            groups = self._tag_groups()
            if gi < 0 or gi >= len(groups):
                return self._page_result([], page, 0, page)
            tag = str(extend.get('tag') or '').strip()
            params = {'Input': '', 'Start': (page - 1) * 20, 'Limit': 20, 'SortId': 0}
            if tag:
                try:
                    params['Tags'] = [int(tag)]
                except Exception:
                    pass
            d = self._call('/api/search/get', params) or {}
            items = [x for x in (self._fmt_video(r) for r in (d.get('List') or [])) if x]
            return self._page_result(items, page, d.get('Total') or 0)

        if tid == 'actors':
            d = self._call('/api/actor/topRank', {}) or {}
            items = [x for x in (self._fmt_actor(r) for r in (d.get('List') or [])) if x]
            return self._page_result(items, 1, len(items), pagecount=1)

        if tid == 'rank':
            period = str(extend.get('period') or 'daily')
            sort = str(extend.get('sort') or 'play')
            region = str(extend.get('region') or '')
            d = self._call('/api/rank/list', {
                'Category': 'video', 'Period': period, 'Sort': sort,
                'Region': region, 'Page': page}) or {}
            items = [x for x in (self._fmt_video(r) for r in (d.get('List') or [])) if x]
            return self._page_result(items, page, d.get('Total') or 0)

        return {'list': [], 'page': page, 'pagecount': page, 'limit': 20, 'total': 0}

    def _rich(self, name, route):
        name = str(name or '').strip()
        if not name:
            return ''
        payload = json.dumps({'id': route, 'name': name}, ensure_ascii=False, separators=(',', ':'))
        return '[a=cr:%s/]%s[/a]' % (payload, name)

    def _actor_detail(self, aid):
        try:
            aid_num = int(aid)
        except Exception:
            return {'list': []}
        d = self._call('/api/actor/detail', {'Id': aid_num}) or {}
        a = d.get('Actor') or {}
        if not isinstance(a, dict) or not a:
            return {'list': []}
        w = self._call('/api/search/get', {
            'Input': '', 'Start': 0, 'Limit': 50, 'ActorId': aid_num,
            'SortId': 2, 'ActorCountMode': 0}) or {}
        entries = []
        for r in (w.get('List') or []):
            vid = r.get('Id')
            title = str(r.get('Title') or '').replace('$', ' ').replace('#', ' ').strip()
            if vid:
                entries.append('%s$play@@%s' % (title or ('%s' % vid), vid))
        meta = '生日：%s  身高：%s  三围：%s-%s-%s  罩杯：%s' % (
            a.get('Birthday') or '-', a.get('Height') or '-',
            a.get('BustCircle') or '-', a.get('WaistCircle') or '-', a.get('HipsCircle') or '-',
            a.get('CupSize') or '-')
        profile = str(a.get('Profile') or '').strip()
        content = meta + ('\n' + profile if profile else '')
        vod = {
            'vod_id': 'a@@%s' % aid,
            'vod_name': a.get('Name') or '',
            'vod_pic': self._pic(a.get('Avatar') or ''),
            'vod_remarks': '%s 部' % (a.get('VideoNum') or 0),
            'vod_content': content,
            'vod_play_from': '作品',
            'vod_play_url': '#'.join(entries),
        }
        return {'list': [vod]}

    def detailContent(self, ids):
        raw = str(ids[0]) if ids else ''
        if raw.startswith('a@@'):
            return self._actor_detail(raw.split('@@', 1)[1])
        if not raw.startswith('v@@'):
            return {'list': []}
        vid = raw.split('@@', 1)[1]
        try:
            vid_num = int(vid)
        except Exception:
            return {'list': []}
        d = self._call('/api/video/detail', {'VideoId': vid_num, 'PlayListId': 0})
        if not isinstance(d, dict):
            return {'list': []}
        v = d.get('Video') or {}
        if not isinstance(v, dict) or not v:
            return {'list': []}
        title = str(v.get('Title') or '').strip()
        desc = str(v.get('Desc') or '').strip()
        tags = v.get('SrcTags') or []
        actors = []
        for a in (d.get('Actors') or []):
            if isinstance(a, dict) and a.get('Id') and a.get('Name'):
                actors.append(self._rich(a['Name'], 'a@@%s' % a['Id']))
        content = desc
        if tags:
            content = ('🏷️ ' + ' '.join(str(x) for x in tags) + ('\n' + content if content else '')).strip()
        vod = {
            'vod_id': raw,
            'vod_name': title or ('视频 %s' % vid),
            'vod_pic': self._pic(v.get('CoverPath') or ''),
            'vod_remarks': _dur(v.get('Duration')),
            'vod_actor': ' '.join(actors),
            'vod_content': content,
            'vod_play_from': '好色先生',
            'vod_play_url': '正片$play@@%s' % vid,
        }
        return {'list': [vod]}

    def searchContent(self, key, quick=False, pg='1'):
        try:
            page = max(1, int(pg or 1))
        except Exception:
            page = 1
        word = str(key or '').strip()
        if not word:
            return {'list': [], 'page': page, 'pagecount': page}
        d = self._call('/api/search/get', {
            'Input': word, 'Start': (page - 1) * 20, 'Limit': 20, 'SortId': 0}) or {}
        items = [x for x in (self._fmt_video(r) for r in (d.get('List') or [])) if x]
        return self._page_result(items, page, d.get('Total') or 0)

    def _pick_path(self, v):
        """从详情 Video 对象里挑一条可用的播放地址。"""
        if not isinstance(v, dict):
            return ''
        path = str(v.get('VideoPath') or '')
        if path:
            return path
        for s in (v.get('Sources') or []):
            for f in ((s or {}).get('Formats') or []):
                for r2 in ((f or {}).get('Resolutions') or []):
                    if isinstance(r2, dict) and r2.get('VideoPath'):
                        return str(r2['VideoPath'])
        for r2 in (v.get('Resolutions') or []):
            if isinstance(r2, dict) and r2.get('VideoPath'):
                return str(r2['VideoPath'])
        return ''

    def playerContent(self, flag, id, vipFlags):
        play_id = unquote(str(id or ''))
        if not play_id.startswith('play@@'):
            return {'parse': 0, 'url': '', 'header': {}}
        vid = play_id.split('@@', 1)[1].split('@@')[0]
        try:
            vid_num = int(vid)
        except Exception:
            return {'parse': 0, 'url': '', 'header': {}}
        path = ''
        d = None
        tried_ticket = False
        for _attempt in range(6):
            if not self.token and not self._auth():
                break
            d = self._call('/api/video/detail', {'VideoId': vid_num, 'PlayListId': 0})
            if not isinstance(d, dict):
                break
            v = d.get('Video') or {}
            path = self._pick_path(v)
            vip = d.get('VipLock') if isinstance(d.get('VipLock'), dict) else None
            # 试看/锁定的判断：返回的是 preview_ 文件，或接口标了「今日额度已用完」
            preview = bool(path and 'preview_' in path)
            locked = bool(d.get('DailyWatchLimitReached') or d.get('PreviewOnly') or preview or not path)
            if not locked:
                self._mark_used()   # 这个账号今天的免费额度用掉了
                break
            if vip:
                # 会员专属片：有观影券就自动用一张，没有就只能试看
                if not tried_ticket and self._use_ticket(vid_num):
                    tried_ticket = True
                    path = ''
                    continue
                break
            # 今日免费额度用完 → 换个没用过的游客账号再取一次
            self._mark_used()
            if not self._switch_account():
                break
            path = ''
        if not path:
            return {'parse': 0, 'url': '', 'header': {}}
        url = path if path.startswith(('http://', 'https://')) else self._cdn() + path
        # .m3u8 走清单解析；/through/ 下的 .mp4 等是直连文件，按文件流输出
        mode = 'm3u8' if url.split('?')[0].lower().endswith('.m3u8') else 'file'
        purl = self.getProxyUrl() + '&mode=' + mode + '&url=' + quote(url, safe='')
        return {
            'parse': 0,
            'playUrl': '',
            'url': purl,
            'header': {'User-Agent': 'Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36'},
        }

    # ------------------------------------------------------------------
    # 本地代理：m3u8 / 分片 / 图片
    # ------------------------------------------------------------------
    def _media_decrypt(self, url, data):
        if '/through/' in url:
            return _n0(data)
        if '/rapid/' in url:
            return _v0(data)
        return _r0(data)

    def _fetch(self, url, timeout=20):
        hdr = {'User-Agent': 'Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36'}
        try:
            r = self.session.get(url, headers=hdr, timeout=timeout, verify=False)
            if r.status_code < 400 and r.content:
                return r.content
        except Exception:
            pass
        try:
            rest = url.split('://', 1)[1]
            path = rest.split('/', 1)[1]
        except Exception:
            return None
        for c in list(self.cdns or []) + [_DEFAULT_CDN]:
            nu = c.rstrip('/') + '/' + path
            if nu == url:
                continue
            try:
                r = self.session.get(nu, headers=hdr, timeout=timeout, verify=False)
                if r.status_code < 400 and r.content:
                    return r.content
            except Exception:
                continue
        return None

    def _seg_proxy(self, url):
        return self.getProxyUrl() + '&mode=seg&url=' + quote(url, safe='')

    def localProxy(self, param):
        param = param or {}
        url = unquote(str(param.get('url') or ''))
        mode = str(param.get('mode') or '')
        if not url:
            return [404, 'text/plain', b'']

        if mode == 'm3u8':
            raw = self._fetch(url)
            if not raw:
                return [404, 'text/plain', b'']
            try:
                data = self._media_decrypt(url, raw)
            except Exception:
                return [404, 'text/plain', b'']
            # 实际内容不是 m3u8（例如直连 mp4）时，直接按文件流返回
            if not data[:32].lstrip().startswith(b'#EXT'):
                mime = 'video/mp4' if (b'ftyp' in data[:32] or b'styp' in data[:32]) else 'application/octet-stream'
                return [200, mime, data]
            txt = data.decode('utf-8', 'ignore')
            out = []
            for line in txt.splitlines():
                s = line.strip()
                if not s:
                    continue
                if s.startswith('#'):
                    if 'URI="' in s:
                        s = re.sub(
                            r'URI="([^"]+)"',
                            lambda m: 'URI="%s"' % self._seg_proxy(urljoin(url, m.group(1))),
                            s)
                    out.append(s)
                else:
                    out.append(self._seg_proxy(urljoin(url, s)))
            return [200, 'application/vnd.apple.mpegurl', '\n'.join(out).encode('utf-8')]

        if mode == 'file':
            raw = self._fetch(url)
            if not raw:
                return [404, 'text/plain', b'']
            try:
                data = self._media_decrypt(url, raw)
            except Exception:
                return [404, 'text/plain', b'']
            mime = 'video/mp4' if (b'ftyp' in data[:32] or b'styp' in data[:32]) else 'application/octet-stream'
            return [200, mime, data]

        if mode == 'seg':
            raw = self._fetch(url)
            if not raw:
                return [404, 'text/plain', b'']
            try:
                data = self._media_decrypt(url, raw)
            except Exception:
                return [404, 'text/plain', b'']
            mime = 'video/mp4' if (b'ftyp' in data[:16] or b'styp' in data[:16]) else 'application/octet-stream'
            return [200, mime, data]

        # 图片（默认）
        raw = self._fetch(url)
        if not raw:
            return [404, 'text/plain', b'']
        try:
            data = self._media_decrypt(url, raw)
        except Exception:
            return [404, 'text/plain', b'']
        if data[:2] == b'\xff\xd8':
            mime = 'image/jpeg'
        elif data[:4] == b'\x89PNG':
            mime = 'image/png'
        elif data[:4] == b'RIFF':
            mime = 'image/webp'
        elif data[:3] == b'GIF':
            mime = 'image/gif'
        else:
            mime = 'image/jpeg'
        return [200, mime, data]

    # ------------------------------------------------------------------
    def isVideoFormat(self, url):
        return True

    def manualVideoCheck(self):
        return None

    def action(self, action):
        return None

    def destroy(self):
        return None
