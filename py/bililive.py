# -*- coding: utf-8 -*-
import re
import sys
import json
import time

sys.path.append('..')
from base.spider import Spider

class Spider(Spider):

    host = "https://live.bilibili.com"
    api = "https://api.live.bilibili.com"
    search_api = "https://api.bilibili.com/x/web-interface/search/type"
    ua = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/148.0.0.0 Safari/537.36"

    headers = {
        "User-Agent": ua,
        "Referer": host + "/",
        "Origin": host,
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "zh-CN,zh;q=0.9",
    }

    style = {"type": "rect"}
    folder_style = {"type": "rect"}
    limit = 30
    cover = "./qyg0.png"

    classes_config = [
        {"type_id": "2", "type_name": "网游"},
        {"type_id": "3", "type_name": "手游"},
        {"type_id": "6", "type_name": "单机游戏"},
        {"type_id": "1", "type_name": "娱乐"},
        {"type_id": "5", "type_name": "电台"},
        {"type_id": "9", "type_name": "虚拟主播"},
        {"type_id": "14", "type_name": "聊天室"},
        {"type_id": "10", "type_name": "生活"},
        {"type_id": "11", "type_name": "知识"},
        {"type_id": "13", "type_name": "赛事"},
        {"type_id": "15", "type_name": "互动玩法"},
        {"type_id": "16", "type_name": "购物"},
    ]

    def init(self, extend=""):
        self.extend = extend
        self.danmu_map = {}

    def getName(self):
        return "B站直播"

    def isVideoFormat(self, url):
        return False

    def manualVideoCheck(self):
        return False

    def destroy(self):
        self.danmu_map = {}

    def localProxy(self, param):
        return None

    def _json(self, url, params=None, headers=None):
        r = self.fetch(url, params=params, headers=headers or self.headers, verify=False)
        text = r.text if hasattr(r, "text") else r.content.decode("utf-8", "ignore")
        return json.loads(text)

    def _search_headers(self):
        headers = dict(self.headers)
        headers["Referer"] = "https://search.bilibili.com/"
        headers["Origin"] = "https://search.bilibili.com"
        return headers

    def _areas(self):
        cached = _AREA_CACHE.get(self.host)
        if cached and time.time() - cached[0] < 86400:
            return cached[1]
        try:
            data = self._json(self.api + "/room/v1/Area/getList", {"show_pin": "1"})
            areas = data.get("data") or []
        except Exception:
            areas = []
        if not areas:
            return []
        _AREA_CACHE[self.host] = (time.time(), areas)
        return areas

    def homeContent(self, filter):
        areas = self._areas()
        if areas:
            classes = [{"type_id": str(a.get("id")), "type_name": a.get("name") or "",
                        "land": 1, "ratio": 1.78} for a in areas if a.get("id") and a.get("name")]
        else:
            classes = [dict(item, land=1, ratio=1.78) for item in self.classes_config]
        return {"class": classes, "list": []}

    def _area(self, parent):
        for area in self._areas():
            if str(area.get("id") or "") == str(parent):
                return area
        return None

    def categoryContent(self, tid, pg, filter, extend):
        tid = str(tid)
        if "_a" in tid and tid.startswith("p"):
            parent, area = tid[1:].split("_a", 1)
            return self._rooms(parent, area, pg)
        if tid.isdigit():
            return self._folders(tid)
        raise RuntimeError("未知直播分区")

    def _folders(self, parent):
        area = self._area(parent)
        subs = (area or {}).get("list") or []
        if not subs:
            return {"page": 1, "pagecount": 1, "limit": 0, "total": 0, "list": []}
        groups = [{
            "vod_id": "p%s_a0" % parent,
            "vod_name": "全部",
            "vod_pic": (subs[0].get("pic") or self.cover),
            "vod_tag": "folder",
            "vod_remarks": "全部直播",
            "style": self.folder_style,
        }]
        for sub in subs:
            if not sub.get("id") or not sub.get("name"):
                continue
            groups.append({
                "vod_id": "p%s_a%s" % (parent, sub.get("id")),
                "vod_name": sub.get("name"),
                "vod_pic": sub.get("pic") or self.cover,
                "vod_tag": "folder",
                "vod_remarks": sub.get("parent_name") or "分区",
                "style": self.folder_style,
            })
        return {"page": 1, "pagecount": 1, "limit": len(groups), "total": len(groups), "list": groups}

    def _rooms(self, parent, area, pg):
        page = _page_number(pg)
        try:
            data = self._json(self.api + "/room/v1/Area/getRoomList", {
                "parent_area_id": str(parent),
                "area_id": str(area),
                "sort_type": "online",
                "page": str(page),
                "page_size": str(self.limit),
            })
        except Exception:
            data = {}
        if data.get("code") not in (0, None):
            raise RuntimeError("B站分区没有获取到直播间")
        rooms = data.get("data") or []
        cards = [self._card(item) for item in rooms if item.get("roomid")]
        cards = [item for item in cards if item]
        return {
            "page": page,
            "pagecount": page + 1 if len(cards) >= self.limit else page,
            "limit": self.limit,
            "total": len(cards) if len(cards) < self.limit else self.limit * (page + 1),
            "list": cards,
        }

    def _card(self, item, keyword=""):
        rid = str(item.get("roomid") or "")
        if not rid:
            return None
        title = _plain(item.get("title") or "")
        uname = _plain(item.get("uname") or "")
        cover = item.get("user_cover") or item.get("cover") or item.get("pic") or self.cover
        if cover.startswith("//"):
            cover = "https:" + cover
        online = item.get("online")
        area = item.get("area_name") or item.get("area") or ""
        remarks = "👤%s" % _count_text(online) if online else ""
        if area:
            remarks = "%s · %s" % (remarks, area) if remarks else area
        if item.get("live_status") == 0:
            remarks = "未开播"
        name = "%s - %s" % (uname, title) if uname and title else (title or uname or rid)
        return {
            "vod_id": rid,
            "vod_name": name,
            "vod_pic": cover,
            "vod_remarks": remarks,
            "vod_content": title,
            "style": self.style,
        }

    def _parse_room_id(self, raw):
        nums = re.findall(r"\d{4,12}", str(raw))
        return nums[-1] if nums else ""

    def detailContent(self, ids):
        if not ids:
            return {"list": []}
        rid = self._parse_room_id(ids[0])
        if not rid:
            return {"list": []}
        try:
            info = (self._json(self.api + "/room/v1/Room/get_info", {"room_id": rid}) or {}).get("data") or {}
        except Exception:
            info = {}
        if not info:
            return {"list": []}
        uname = ""
        face = ""
        try:
            anchor = (self._json(self.api + "/live_user/v1/UserInfo/get_anchor_in_room", {"roomid": rid}) or {}).get("data") or {}
            base = anchor.get("info") or {}
            uname = base.get("uname") or ""
            face = base.get("face") or ""
        except Exception:
            pass
        title = info.get("title") or uname or rid
        cover = info.get("user_cover") or info.get("keyframe") or face or self.cover
        playlist = []
        play_from = "B站直播"
        if info.get("live_status") == 1:
            urls = self._play_urls(rid)
            if urls:
                playlist = ["原画$%s" % urls[0]]
                for url in urls:
                    self.danmu_map[url] = rid
        vod = {
            "vod_id": rid,
            "vod_name": "%s - %s" % (uname, title) if uname else title,
            "vod_pic": cover,
            "vod_year": "",
            "vod_area": info.get("area_name") or "",
            "vod_remarks": "直播中" if info.get("live_status") == 1 else "未开播",
            "vod_actor": uname,
            "vod_content": info.get("description") or title,
            "vod_play_from": play_from,
            "vod_play_url": "#".join(playlist),
        }
        return {"list": [vod]}

    def _play_urls(self, rid):
        try:
            data = self._json(self.api + "/xlive/web-room/v1/playUrl/playUrl", {
                "cid": rid,
                "platform": "web",
                "qn": "10000",
                "https_url_req": "1",
            })
        except Exception:
            return []
        if data.get("code") not in (0, None):
            return []
        urls = []
        for item in ((data.get("data") or {}).get("durl") or []):
            url = item.get("url") or ""
            if url and url not in urls:
                urls.append(url)
        return urls

    def playerContent(self, flag, id, vipFlags):
        if not id:
            return {"parse": 0, "url": "", "header": self.headers}
        result = {
            "parse": 0,
            "url": id,
            "header": {
                "User-Agent": self.ua,
                "Referer": self.host + "/",
            },
        }
        room_id = self.danmu_map.get(id)
        if room_id:
            result["danmaku"] = "http://127.0.0.1:9978/proxy?do=bildanmu&room_id=%s" % room_id
        return result

    def searchContent(self, key, quick, pg="1"):
        page = _page_number(pg)
        keyword = str(key or "").strip()
        if not keyword:
            return {"page": page, "pagecount": page, "limit": 0, "total": 0, "list": []}
        data = {}
        for attempt in range(2):
            try:
                data = self._json(self.search_api, {
                    "search_type": "live_room",
                    "keyword": keyword,
                    "page": str(page),
                }, headers=self._search_headers())
            except Exception:
                data = {}
            if (data.get("data") or {}).get("result"):
                break
            if attempt == 0:
                time.sleep(0.8)
        result = (data.get("data") or {}).get("result") or []
        cards = [self._card(item, keyword) for item in result]
        cards = [item for item in cards if item]
        pages = (data.get("data") or {}).get("numPages") or 0
        return {
            "page": page,
            "pagecount": pages or (page + 1 if len(cards) >= 20 else page),
            "limit": len(cards),
            "total": (data.get("data") or {}).get("numResults") or len(cards),
            "list": cards,
        }


_AREA_CACHE = {}


def _page_number(value):
    try:
        number = int(str(value).strip())
    except Exception:
        number = 1
    return number if number > 0 else 1


def _plain(text):
    return re.sub(r"<[^>]+>", "", str(text or "")).replace("&amp;", "&").strip()


def _count_text(value):
    try:
        count = int(value)
    except Exception:
        return str(value or "")
    if count >= 100000000:
        return "%.0f亿" % (count / 100000000.0)
    if count >= 10000:
        return "%.1f万" % (count / 10000.0)
    return str(count)
