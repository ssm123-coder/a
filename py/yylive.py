# -*- coding: utf-8 -*-
import json
import re
import ssl
import sys
import time
import urllib.parse
import urllib.request
import uuid

sys.path.append('..')
from base.spider import Spider

YY = "https://www.yy.com"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/148.0.0.0 Safari/537.36"
VERSION = "5.23.0-beta.2"
NAME = "YY直播"

STYLE = {"type": "rect"}
FOLDER = {"type": "rect"}
COVER = "./qyg32.png"

CATEGORY_CACHE = {}
DIRECTORY_CACHE = {}
ROOM_CACHE = {}
STREAM_CACHE = {}
CARD_CACHE = {}

CLASSES_CONFIG = [
    {"type_id": "1", "type_name": "娱乐", "land": 1},
    {"type_id": "2", "type_name": "游戏", "land": 1},
    {"type_id": "3", "type_name": "其他", "land": 1},
]


class Spider(Spider):

    def init(self, extend=""):
        self.extend = extend
        self.danmu_map = {}

    def getName(self):
        return NAME

    def isVideoFormat(self, url):
        return False

    def manualVideoCheck(self):
        return False

    def destroy(self):
        self.danmu_map = {}
        ROOM_CACHE.clear()
        STREAM_CACHE.clear()
        CARD_CACHE.clear()

    def localProxy(self, param):
        return None

    # ==================== 基础请求 ====================

    def _headers(self):
        return {
            "User-Agent": UA,
            "Referer": YY + "/",
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "zh-CN,zh;q=0.9",
        }

    def _json(self, url, params=None, headers=None):
        resp = self.fetch(url, params=params, headers=headers or self._headers(), verify=False)
        text = resp.text if hasattr(resp, "text") else resp.content.decode("utf-8", "ignore")
        return json.loads(text)

    def _text(self, url, headers=None):
        resp = self.fetch(url, headers=headers or self._headers(), verify=False)
        return resp.text if hasattr(resp, "text") else resp.content.decode("utf-8", "ignore")

    # ==================== 分类 ====================

    def _groups(self):
        cached = CATEGORY_CACHE.get("groups")
        if cached and time.time() - cached[0] < 86400:
            return cached[1]
        try:
            data = self._json(YY + "/yyweb/module/data/header")
            tabs = data.get("categoryTabs") or []
        except Exception:
            tabs = []
        items = []
        for tab in tabs:
            subs = []
            for nav in tab.get("navs") or []:
                ident = nav.get("id")
                title = nav.get("title")
                url = _pick(nav.get("url"))
                if ident and title and url:
                    subs.append({"id": str(ident), "name": str(title).strip(), "url": url})
            ident = str(tab.get("id") or "")
            name = str(tab.get("title") or "").strip()
            if ident and name and subs:
                items.append({"id": ident, "name": name, "subs": subs})
        if not items:
            items = [
                {"id": "1", "name": "娱乐", "subs": [
                    {"id": "7", "name": "音乐", "url": YY + "/music/"},
                    {"id": "8", "name": "脱口秀", "url": YY + "/show/"},
                    {"id": "4", "name": "舞蹈", "url": YY + "/dancing"},
                ]},
                {"id": "2", "name": "游戏", "subs": [
                    {"id": "15", "name": "王者荣耀", "url": YY + "/game/"},
                    {"id": "23", "name": "英雄联盟", "url": YY + "/chicken/lol"},
                ]},
                {"id": "3", "name": "其他", "subs": [
                    {"id": "42", "name": "综合", "url": YY + "/others/zonghe"},
                ]},
            ]
        CATEGORY_CACHE["groups"] = (time.time(), items)
        return items

    def homeContent(self, filter):
        try:
            groups = self._groups()
        except Exception:
            groups = []
        classes = [{"type_id": item["id"], "type_name": item["name"], "land": 1, "ratio": 1.78}
                   for item in groups]
        return {"class": classes or CLASSES_CONFIG, "list": []}

    def homeVideoContent(self):
        return {"list": []}

    def categoryContent(self, tid, pg, filter, extend):
        text = str(tid or "yy").strip()
        page = _page_number(pg)
        extend = extend if isinstance(extend, dict) else {}

        picked = str(extend.get("game") or extend.get("cateId") or "").strip()
        if picked:
            if not re.fullmatch(r"\d+", picked):
                raise RuntimeError("分类编号格式错误")
            return self._game_rooms(picked, page)

        direct = re.match(r"^(?:yy/g/|game_)(\d+)$", text)
        if direct:
            return self._game_rooms(direct.group(1), page)

        groups = self._groups()
        if any(item["id"] == text for item in groups):
            return self._folders(text, page)
        if re.fullmatch(r"\d+", text):
            return self._game_rooms(text, page)
        if text != "yy":
            raise RuntimeError("未知直播分区")
        return self._folders(groups[0]["id"], page)

    def _find(self, ident):
        for tab in self._groups():
            if tab["id"] == str(ident):
                return tab
            for sub in tab["subs"]:
                if sub["id"] == str(ident):
                    return sub
        return None

    def _folders(self, group, page):
        tab = next((item for item in self._groups() if item["id"] == str(group)), None)
        if not tab:
            return self._game_rooms(group, page)
        cards = [{
            "vod_id": "game_" + item["id"],
            "vod_name": item["name"],
            "vod_pic": COVER,
            "vod_remarks": "分区",
            "vod_tag": "folder",
            "style": dict(FOLDER),
        } for item in tab["subs"]]
        return {"list": cards, "page": page, "pagecount": 1,
                "limit": max(1, len(cards)), "total": len(cards)}

    def _directory(self, game):
        game = str(game)
        cached = DIRECTORY_CACHE.get(game)
        if cached and time.time() - cached[0] < 20:
            return cached[1]
        if game == "0":
            return {"moduleId": -1, "biz": "index", "subBiz": "idx"}
        item = self._find(game)
        if not item or not item.get("url"):
            raise RuntimeError("未知YY分类")
        html = self._text(item["url"])
        block = re.search(r"pageBar\s*:\s*\{([^}]+)\}", html)
        source = block.group(1) if block else ""
        total = re.search(r"\btotalCount\s*:\s*(-?\d+)", source)
        module = re.search(r"\bmoduleId\s*:\s*(-?\d+)", source)
        biz = re.search(r"""\bbiz\s*:\s*["']([^"']+)["']""", source)
        sub = re.search(r"""\bsubBiz\s*:\s*["']([^"']+)["']""", source)
        if not total or not module or not biz or not sub:
            raise RuntimeError("YY分类分页数据无效")
        if int(module.group(1)) == 0 and int(total.group(1)) == 0:
            directory = {"total": 0}
        else:
            directory = {"moduleId": int(module.group(1)),
                         "biz": biz.group(1), "subBiz": sub.group(1)}
        DIRECTORY_CACHE[game] = (time.time(), directory)
        return directory

    def _game_rooms(self, game, page):
        directory = self._directory(game)
        if directory.get("total") == 0:
            return _page([], page, 60, 0)
        params = dict(directory)
        params.update({"page": page, "pageSize": 60})
        data = self._json(YY + "/more/page.action", params)
        if data.get("resultCode") != 0:
            raise RuntimeError("YY直播列表格式错误")
        body = data.get("data") or {}
        total = _int(body.get("totalCount"), -1)
        if total < 0:
            raise RuntimeError("YY直播列表格式错误")
        listing = body.get("data")
        if listing is None and total == 0:
            return _page([], page, 60, 0)
        if not isinstance(listing, list):
            raise RuntimeError("YY直播列表格式错误")
        cards = [card for card in (_room_card(item) for item in listing) if card]
        return _page(cards, page, 60, total)

    # ==================== 房间详情 ====================

    def _room(self, ident):
        cached = ROOM_CACHE.get(ident)
        if cached and time.time() - cached[0] < 5:
            return cached[1]
        sid, ssid = (str(ident).split("_", 1) + [""])[:2]
        if not re.fullmatch(r"\d+", sid or ""):
            raise RuntimeError("YY直播房间编号格式错误")
        if not ssid:
            html = self._text(YY + "/" + sid)
            block = re.search(r"\bvar\s+pageInfo\s*=\s*\{([\s\S]*?)\r?\n\s*\};", html)
            source = block.group(1) if block else ""
            found_sid = re.search(r"""\bsid\s*:\s*["'](\d+)["']""", source)
            found_ssid = re.search(r"""\bssid\s*:\s*["'](\d+)["']""", source)
            if not found_sid or not found_ssid:
                raise RuntimeError("YY房间不存在或资料无效")
            sid = found_sid.group(1)
            ssid = found_ssid.group(1)
        if not re.fullmatch(r"\d+", ssid):
            raise RuntimeError("YY直播房间编号格式错误")
        data = self._json("%s/api/liveInfoDetail/%s/%s/0" % (YY, sid, ssid))
        if data.get("resultCode") != 0:
            raise RuntimeError("YY详情回应错误")
        room = data.get("data")
        if not isinstance(room, dict) or not room.get("name"):
            raise RuntimeError("YY目前未开播或房间不存在")
        if not re.fullmatch(r"\d+", str(room.get("sid") or "")):
            room["sid"] = sid
        if not re.fullmatch(r"\d+", str(room.get("ssid") or "")):
            room["ssid"] = ssid
        ROOM_CACHE[ident] = (time.time(), room)
        return room

    def _stream(self, ident):
        cached = STREAM_CACHE.get(ident)
        if cached and time.time() - cached[0] < 5:
            return cached[1]
        room = self._room(ident)
        sid = str(room["sid"])
        ssid = str(room["ssid"])
        stamp = int(time.time() * 1000)
        payload = {
            "head": {"seq": stamp, "appidstr": "0", "bidstr": "120", "cidstr": sid,
                     "sidstr": ssid, "uid64": 0, "client_type": 108, "client_ver": VERSION,
                     "stream_sys_ver": 1, "app": "www.yy.com", "playersdk_ver": VERSION,
                     "thundersdk_ver": "0", "streamsdk_ver": VERSION},
            "client_attribute": {"client": "web", "model": "web0", "cpu": "", "graphics_card": "",
                                 "os": "chrome", "osversion": "148.0.0.0", "vsdk_version": "",
                                 "app_identify": "", "app_version": "", "business": "",
                                 "width": "1920", "height": "1080", "scale": "", "client_type": 8, "h265": 0},
            "avp_parameter": {"version": 1, "client_type": 8, "service_type": 0, "imsi": 0,
                              "send_time": stamp // 1000, "line_seq": -1, "gear": 4,
                              "ssl": 1, "stream_format": 0},
        }
        url = "https://stream-manager.yy.com/v3/channel/streams?" + urllib.parse.urlencode({
            "uid": 0, "cid": sid, "sid": ssid, "appid": 0,
            "sequence": stamp, "encode": "json",
        })
        headers = dict(self._headers(), **{
            "Origin": YY,
            "Content-Type": "application/json; charset=utf-8",
        })
        body = json.dumps(payload)
        data = None
        # 宿主 fetch 只保证 GET；部分宿主支持 method/data 时这里可直接完成 POST
        try:
            resp = self.fetch(url, headers=headers, data=body, method="POST", verify=False)
            text = resp.text if hasattr(resp, "text") else resp.content.decode("utf-8", "ignore")
            data = json.loads(text)
            if not _has_stream(data):
                data = None
        except Exception:
            data = None
        if data is None:
            ctx = ssl._create_unverified_context()
            req = urllib.request.Request(url, data=body.encode("utf-8"), method="POST", headers=headers)
            with urllib.request.urlopen(req, timeout=20, context=ctx) as resp:
                data = json.loads(resp.read().decode("utf-8", "ignore"))
        source = _stream_url(data)
        result = {
            "url": source + ("&" if "?" in source else "?") + "playeruid=0&uuid=" + uuid.uuid4().hex,
            "header": {"User-Agent": UA, "Referer": YY + "/"},
            "format": "video/x-flv",
        }
        STREAM_CACHE[ident] = (time.time(), result)
        return result

    def _detail_vod(self, ident):
        room = self._room(ident)
        sid = str(room["sid"])
        ssid = str(room["ssid"])
        online = str(room.get("liveOn", "1")) != "0"
        anchor = _text(room.get("name"), 40)
        title = _text(room.get("desc"), 80) or anchor
        pic = room.get("thumb2") or room.get("thumb") or room.get("avatar") or COVER
        users = _int(room.get("users"), 0)
        play_url = ""
        if online:
            try:
                play_url = self._stream(ident)["url"]
                self.danmu_map[play_url] = "%s_%s" % (sid, ssid)
            except Exception:
                play_url = ""
        remarks = ("%s人在看" % _count(users)) if users > 0 else ("直播中" if online else "未开播")
        lines = ["状态：" + ("直播中" if online else "未开播")]
        if room.get("biz"):
            lines.append("分区：" + str(room.get("biz")))
        if users > 0:
            lines.append("人气：" + _count(users))
        if anchor:
            lines.append("主播：" + anchor)
        vod = {
            "vod_id": "%s_%s" % (sid, ssid),
            "vod_name": title or anchor,
            "vod_pic": _image(pic),
            "vod_remarks": remarks,
            "vod_actor": anchor,
            "vod_content": "\n".join(lines),
            "vod_play_from": NAME,
            "vod_play_url": ("直播$" + play_url) if play_url else "",
            "style": dict(STYLE),
        }
        return vod

    def detailContent(self, ids):
        if not ids:
            return {"list": []}
        result = []
        for raw in ids:
            ident = _room_ident(raw)
            if not ident:
                continue
            try:
                result.append(self._detail_vod(ident))
            except Exception:
                card = CARD_CACHE.get(ident) or {}
                result.append({
                    "vod_id": ident,
                    "vod_name": card.get("vod_name") or ident,
                    "vod_pic": card.get("vod_pic") or "",
                    "vod_remarks": "未开播",
                    "vod_play_from": NAME,
                    "vod_play_url": "",
                    "style": dict(STYLE),
                })
        return {"list": result}

    def playerContent(self, flag, id, vipFlags):
        if not id:
            return {"parse": 0, "url": "", "header": self._headers()}
        url = str(id)
        room = self.danmu_map.get(url)
        if not room and re.fullmatch(r"\d+(?:_\d+)?", url):
            room = _danmu_room(url)
            try:
                url = self._stream(room)["url"]
                self.danmu_map[url] = room
            except Exception:
                pass
        result = {
            "parse": 0,
            "url": url,
            "header": {"User-Agent": UA, "Referer": YY + "/"},
        }
        if room:
            result["danmaku"] = ("http://127.0.0.1:9978/proxy?do=yydanmu&room_id=%s"
                                 % room)
        return result

    # ==================== 搜索 ====================

    def searchContent(self, key, quick, pg="1"):
        page = _page_number(pg)
        keyword = str(key or "").strip()
        if not keyword:
            return _page([], page, 15, 0)
        data = self._json(YY + "/apiSearch/doSearch.json",
                          {"q": keyword, "t": 1, "n": page, "s": 15})
        body = data.get("data") if isinstance(data, dict) else None
        response = ((body or {}).get("searchResult") or {}).get("response", {}).get("1") \
            if isinstance(body, dict) else None
        if not isinstance(response, dict):
            return _page([], page, 15, 0)
        docs = response.get("docs")
        if not isinstance(docs, list):
            docs = []
        cards = [card for card in (_room_card(item) for item in docs) if card]
        total_pages = _int((body or {}).get("totalPage"), 0)
        total = _int(response.get("numFound"), 0)
        return {"list": cards if page <= max(1, total_pages) else [],
                "page": page, "pagecount": max(1, total_pages),
                "limit": 15, "total": max(total, len(cards))}


# ==================== 工具 ====================

def _pick(url):
    if isinstance(url, str) and re.match(r"^https?://www\.yy\.com/", url):
        return url.replace("http:", "https:", 1)
    return ""


def _image(value):
    if not isinstance(value, str):
        return ""
    return "https:" + value[2:] if value.startswith("//") else value


def _room_card(item):
    if not isinstance(item, dict):
        return None
    sid = str(item.get("sid") or "")
    ssid = "" if item.get("ssid") is None else str(item.get("ssid"))
    if not re.fullmatch(r"\d+", sid):
        return None
    if ssid and not re.fullmatch(r"\d+", ssid):
        return None
    ident = "%s_%s" % (sid, ssid) if ssid else sid
    anchor = _text(item.get("name"), 40)
    topic = _text(item.get("desc") or item.get("stageName"), 60)
    offline = str(item.get("liveOn")) == "0"
    name = topic or anchor or ident
    if anchor and topic and anchor != topic:
        name = "%s - %s" % (topic, anchor)
    remarks = anchor or ("未开播" if offline else "直播中")
    if offline:
        remarks = remarks + " · 未开播"
    card = {
        "vod_id": ident,
        "vod_name": name,
        "vod_pic": _image(item.get("thumb2") or item.get("thumb") or item.get("headurl")
                          or item.get("avatar")),
        "vod_remarks": remarks,
        "style": dict(STYLE),
    }
    CARD_CACHE[ident] = card
    return card


def _room_ident(raw):
    text = str(raw or "").strip()
    if not text:
        return ""
    try:
        text = urllib.parse.unquote(text)
    except Exception:
        pass
    match = re.search(r"\b(\d{1,12})(?:_(\d{1,12}))?\b", text)
    if not match:
        return ""
    if match.group(2):
        return "%s_%s" % (match.group(1), match.group(2))
    return match.group(1)


def _danmu_room(room):
    parts = (str(room).split("_", 1) + [""])[:2]
    return "%s_%s" % (parts[0], parts[1] or parts[0])


def _has_stream(data):
    return isinstance(data, dict) and isinstance(data.get("channel_stream_info"), dict)


def _stream_url(result):
    if not isinstance(result, dict):
        raise RuntimeError("YY播放数据无效")
    streams = (result.get("channel_stream_info") or {}).get("streams")
    addresses = (result.get("avp_info_res") or {}).get("stream_line_addr")
    if not isinstance(streams, list) or not isinstance(addresses, dict):
        raise RuntimeError("YY播放数据无效")
    for item in streams:
        if not isinstance(item, dict) or item.get("type") != 2 or not isinstance(item.get("json"), str):
            continue
        try:
            info = json.loads(item["json"])
        except Exception:
            continue
        if not isinstance(info, dict) or info.get("is_cdn") != 1 or info.get("encoderType") != 100:
            continue
        node = addresses.get("%s_%s" % (item.get("appidstr"), item.get("stream_name")))
        url = node.get("cdn_info", {}).get("url") if isinstance(node, dict) else None
        if isinstance(url, str) and re.match(r"^https?://", url):
            return url
    raise RuntimeError("YY目前没有可播放的直播")


def _page(items, current, limit, total=None):
    size = max(1, limit or 20)
    amount = len(items) if total is None else total
    return {
        "list": items,
        "page": current,
        "pagecount": 1 if total is None else max(1, -(-amount // size)),
        "limit": size,
        "total": amount,
    }


def _page_number(value):
    text = str(value).strip()
    return max(1, int(text)) if re.fullmatch(r"-?\d+", text) else 1


def _int(value, default=0):
    try:
        return int(float(value))
    except Exception:
        return default


def _text(value, limit=40):
    text = re.sub(r"\s+", " ", str(value if value is not None else "")).strip()
    return text[:limit]


def _count(value):
    try:
        number = float(value)
    except Exception:
        return ""
    if number <= 0:
        return ""
    if number >= 100000000:
        return "%.1f亿" % (number / 100000000)
    if number >= 10000:
        return "%.1f万" % (number / 10000)
    return str(int(number))
