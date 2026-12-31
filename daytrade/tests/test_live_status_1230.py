"""2026-12-30：Discord 顯示最後掃描、資料更新、下次掃描時間（改同一則，不多發）；3 分鐘連買連賣的通知附時間。"""
import io
import json
import urllib.error
from datetime import datetime, timedelta

import pytest

from dt import live, output
from dt.debug import TZ

HOOK = "https://discord.com/api/webhooks/1/x"


class Clock:
    def __init__(self, *hm): self.t = datetime(2026, 12, 31, *hm, tzinfo=TZ)
    def now(self): return self.t
    def sleep(self, s): self.t += timedelta(seconds=s)


@pytest.fixture
def hook(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    calls, fail = [], []
    for e in ("DISCORD_WEBHOOK_URL", "DISCORD_WEBHOOK_BIG"):
        monkeypatch.delenv(e, raising=False)
    monkeypatch.setenv("DISCORD_WEBHOOK_REPORT", HOOK)
    monkeypatch.setenv("DISCORD_WEBHOOK_BIG", HOOK + "big")

    def urlopen(req, timeout=None):
        calls.append((req.get_method(), req.full_url, json.loads(req.data)["content"]))
        if fail:
            raise urllib.error.HTTPError(req.full_url, fail.pop(), "x", {}, None)
        return io.BytesIO(b'{"id": "77"}')
    monkeypatch.setattr(output.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(live, "EVENTS_PATH", str(tmp_path / "docs" / "data" / "live_events.json"))
    return calls, fail


def site(tmp_path, end="09:20"):
    (tmp_path / "docs" / "data").mkdir(parents=True, exist_ok=True)
    (tmp_path / "docs" / "data" / "stocks.json").write_text(json.dumps({"stocks": [{"code": "U1", "name": "甲", "mkt": "TWSE", "t": [2000] * 5}]}))
    return {"live": {"watch": ["AAA"], "end": end, "flow": False, "pick": False}}


class Mis:
    """U1 每分鐘外盤大單，AAA 不動。"""
    def __init__(self, clock): self.clock, self.n = clock, 0
    def fetch(self, exch):
        t = self.clock.now().strftime("%H:%M:%S")
        if any("U1" in e for e in exch):
            self.n += 1
            z = 101 + self.n * 0.1
            return b"{}", [{"c": "U1", "n": "甲", "z": str(z), "v": str(1000 + 1500 * self.n), "y": "100", "o": "100", "h": str(z), "l": "100",
                            "b": f"{z - .1}_", "a": f"{z}_", "g": "5_", "f": "5_", "t": t}]
        return b"{}", [{"c": "AAA", "n": "A", "z": "100", "v": "5", "y": "100", "b": "99_", "a": "101_", "t": t}]


def test_muted_streak_is_recorded_but_not_pushed(hook, tmp_path, monkeypatch):
    monkeypatch.setattr(live, "_NFILT", live.nf._merge({}))        # 2026-12-31 起預設停推
    calls, _ = hook
    clock = Clock(8, 56)
    live.run_live(site(tmp_path), None, sleep=clock.sleep, now_fn=clock.now, mis=Mis(clock))
    assert not [c for c in calls if "大單連買／連賣訊號" in c[2]]
    ev = json.load(open(live.EVENTS_PATH, encoding="utf-8"))["events"]
    assert [e for e in ev if e["type"] == "streak"]                # 網站和績效照樣有紀錄
    assert "通知 0 則" in [c[2] for c in calls if "即時監控結束" in c[2]][-1]


def test_one_status_message_is_edited_in_place(hook, tmp_path, monkeypatch):
    calls, _ = hook
    monkeypatch.setattr(live, "_NFILT", live.nf._merge({"events": {"streak": True}}))   # 測推播格式；預設停推
    clock = Clock(8, 56)
    live.run_live(site(tmp_path), None, sleep=clock.sleep, now_fn=clock.now, mis=Mis(clock))
    new = [c for c in calls if c[0] == "POST" and "即時監控啟動" in c[2]]
    edits = [c for c in calls if c[0] == "PATCH"]
    assert len(new) == 1 and new[0][1].endswith("?wait=true")                     # 一天只有一則，其餘都是改內容
    assert 18 <= len(edits) <= 26 and {c[1] for c in edits} == {HOOK + "/messages/77"}
    assert all(k in edits[5][2] for k in ("最後掃描", "資料更新", "下次掃描", "全部 1 檔都在"))
    assert "已收盤" in edits[-1][2]
    big = [c[2] for c in calls if "大單連買" in c[2]]
    assert big and "3 分鐘內連 3 次" in big[0] and "🕐 最後掃描 09:" in big[0] and "下次掃描 09:" in big[0]


def test_restart_keeps_editing_the_same_message(hook, tmp_path):
    calls, _ = hook
    clock = Clock(8, 56)
    live.run_live(site(tmp_path, "09:10"), None, sleep=clock.sleep, now_fn=clock.now, mis=Mis(clock))
    calls.clear()
    clock.t = clock.t.replace(hour=9, minute=11)
    live.run_live(site(tmp_path, "09:15"), None, sleep=clock.sleep, now_fn=clock.now, mis=Mis(clock))
    assert not [c for c in calls if "即時監控啟動" in c[2] and c[0] == "POST"] and [c for c in calls if c[0] == "PATCH"]


def test_card_failures_are_bounded_and_deleted_message_is_reposted(hook):
    calls, fail = hook
    mon, stats = live.Monitor({}, live.live_cfg({})), {"sent": 0}
    card = live.StatusCard(mon, None, stats, "📡 即時監控啟動", "2026-12-31")
    assert card.push(0) and stats["sent"] == 1
    for _ in range(6):                                                              # 訊息一直被刪：最多重發到 3 則
        fail.append(404)
        card.push(0)
        card.push(0)
    assert sum(c[0] == "POST" for c in calls) == 3


def test_slow_batches_are_called_out():
    mon = live.Monitor({}, live.live_cfg({}))
    sc = live.Scanner(mon, Mis(None), [["a", "b"], ["c"]], None, live.new_scan())
    now = datetime(2026, 12, 31, 10, 0, tzinfo=TZ).timestamp()
    sc.start, sc.ok, sc.due, sc.data_t = now - 3000, {0: now - 200, 1: now - 5}, {0: now + 9, 1: now + 50}, "09:59:50"
    t = live.StatusCard(mon, sc, {}, "頭", "2026-12-31").text(now)
    assert "**09:59:55**" in t and "**09:59:50**" in t and "**10:00:09**" in t and "2 檔超過 150 秒沒更新" in t
