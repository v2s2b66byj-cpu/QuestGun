"""螢幕偵測、自動選螢幕、解析度改變、事件記錄、外掛安裝的離線測試。不需要 VR、不需要 Windows。

真正向 Windows 查詢螢幕的那幾個呼叫在這裡跑不到；這裡檢查的是結構大小、挑選和比對的邏輯，以及主迴圈怎麼用它們。"""
import ctypes, json, pathlib, sys, tempfile, time, types
import numpy as np
ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import questgun as q

tmp = pathlib.Path(tempfile.mkdtemp())
q.BASE_DIR = tmp
q.CALIB_FILE = tmp / "calib.json"
q.LOOP_HZ = 500
q.OFFSCREEN_RELOAD = None

fails = []
def check(name, cond, detail=""):
    print(("通過　" if cond else "失敗　") + name + (f"　{detail}" if detail else ""))
    if not cond: fails.append(name)

def mon(rect, device, name="", pixels=None, inch=None, primary=False, hz=60, link=""):
    return {"rect": rect, "device": device, "primary": primary, "pixels": pixels or (rect[2], rect[3]),
            "hz": hz, "name": name, "link": link, "inch": inch}

# ── 1. Windows 結構的大小和欄位位置（寫錯的話，查解析度和型號會拿到亂碼）──
sizes = {q._MONITORINFOEXW: 104, q._DEVMODEW: 220, q._DC_PATH: 72, q._DC_HEADER: 20, q._DC_SOURCE_NAME: 84, q._DC_TARGET_NAME: 420}
check("結構大小", all(ctypes.sizeof(t) == n for t, n in sizes.items()), str({t.__name__: ctypes.sizeof(t) for t in sizes}))
check("欄位位置", (q._DEVMODEW.dmPelsWidth.offset, q._DEVMODEW.dmPelsHeight.offset, q._DEVMODEW.dmDisplayFrequency.offset,
                 q._MONITORINFOEXW.szDevice.offset, q._DC_PATH.dstAdapter.offset, q._DC_PATH.dstId.offset,
                 q._DC_TARGET_NAME.monitorFriendlyDeviceName.offset) == (172, 176, 184, 40, 20, 28, 36))
buf = (ctypes.c_uint16 * 32)(*[ord(c) for c in "\\\\.\\DISPLAY2"])
check("寬字元陣列轉字串", q._wstr(buf) == "\\\\.\\DISPLAY2")

# ── 2. 自動選螢幕 ──
desk = mon((0, 0, 2560, 1440), r"\\.\DISPLAY1", "DELL U2723QE", inch=27, primary=True, link="DisplayPort")
tv = mon((2560, 0, 3840, 2160), r"\\.\DISPLAY2", "LG TV SSCR2", inch=65, hz=120, link="HDMI")
check("自動：選面板最大的", q.pick_monitor("auto", [desk, tv]) == 1)
check("自動：吋數查不到時比解析度", q.pick_monitor("auto", [dict(desk, inch=None), dict(tv, inch=None)]) == 1)
check("自動：都一樣時用主螢幕", q.pick_monitor("auto", [mon((0, 0, 1920, 1080), "A"), mon((1920, 0, 1920, 1080), "B", primary=True)]) == 1)
check("只有一個螢幕", q.pick_monitor("auto", [(0, 0, 1920, 1080)]) == 0)
check("指定編號；超出範圍用最後一個；亂填當成自動", (q.pick_monitor(0, [desk, tv]), q.pick_monitor("1", [desk, tv]),
                                          q.pick_monitor(7, [desk, tv]), q.pick_monitor("電視", [desk, tv])) == (0, 1, 1, 1))

# ── 3. 給人看的描述 ──
label = q.monitor_label(tv)
check("描述包含型號、解析度、更新率、吋數、接法", all(t in label for t in ("LG TV SSCR2", "3840×2160", "120 Hz", "約 65 吋", "HDMI")), label)
scaled = mon((0, 0, 2560, 1440), r"\\.\DISPLAY1", "TV", pixels=(3840, 2160), primary=True)
label = q.monitor_label(scaled)
check("被 Windows 縮放時兩個數字都講", "3840×2160" in label and "程式看到的是 2560×1440" in label and "150%" in label and "主螢幕" in label, label)
check("只有位置大小的舊格式也能描述", q.monitor_label((0, 0, 1920, 1080)) == "螢幕　1920×1080（主螢幕）", q.monitor_label((0, 0, 1920, 1080)))

# ── 4. 校正檔是不是替這個螢幕量的 ──
check("新格式：同一個螢幕換了解析度仍然有效", q.same_screen({"monitor": [0, 0, 2560, 1440], "monitor_id": "X"}, (0, 0, 3840, 2160), "X"))
check("新格式：換了螢幕就無效", not q.same_screen({"monitor": [0, 0, 2560, 1440], "monitor_id": "X"}, (0, 0, 2560, 1440), "Y"))
check("舊格式：位置和長寬比相同就當成同一個螢幕", q.same_screen({"monitor": [0, 0, 2560, 1440]}, (0, 0, 2560, 1440), "X")
      and q.same_screen({"monitor": [0, 0, 2560, 1440]}, (0, 0, 3840, 2160), "X"))
check("舊格式：位置或長寬比不同就不是", not q.same_screen({"monitor": [0, 0, 2560, 1440]}, (2560, 0, 2560, 1440), "X")
      and not q.same_screen({"monitor": [0, 0, 2560, 1440]}, (0, 0, 3440, 1440), "X") and not q.same_screen({}, (0, 0, 1920, 1080), "X"))

# ── 5. 設定視窗（假的 tkinter 元件）──
class _Var:
    def __init__(self, value=None): self.v = value
    def get(self): return self.v
class _Widget:
    def __init__(self, *a, **k): self.k, self.i = k, 0
    def grid(self, *a, **k): pass
    def current(self, i=None):
        if i is None: return self.i
        self.i = i
    def __getattr__(self, name): return lambda *a, **k: None
tk = types.ModuleType("tkinter"); ttk = types.ModuleType("tkinter.ttk")
tk.Tk = tk.Scale = _Widget; tk.DoubleVar = tk.StringVar = tk.BooleanVar = _Var
ttk.Frame = ttk.Label = ttk.Entry = ttk.Combobox = ttk.Checkbutton = ttk.Button = _Widget
tk.ttk = ttk; sys.modules["tkinter"] = tk; sys.modules["tkinter.ttk"] = ttk

settings = dict(q.DEFAULT_SETTINGS)
check("新安裝的預設是自動選螢幕", settings["monitor"] == "auto")
win = q.SettingsWindow(settings, [desk, tv])
names = win.monitor_box.k["values"]
check("選單第一項是自動，並寫出選到哪一個", len(names) == 3 and names[0].startswith("自動：LG TV SSCR2") and win.monitor_box.current() == 0, names[0])
win.finish("start")
check("沒改就存成自動", settings["monitor"] == "auto")
win = q.SettingsWindow(settings, [desk, tv]); win.monitor_box.current(1); win.finish("start")
check("手動選第一個螢幕存成編號 0", settings["monitor"] == 0)
win = q.SettingsWindow(settings, [desk, tv])
check("舊設定檔的編號照舊對到同一個螢幕", win.monitor_box.current() == 1)
win.finish(None)
win = q.SettingsWindow({**settings, "monitor": 5}, [(0, 0, 1920, 1080)]); win.finish(None)
check("螢幕少了一個也不會出錯", True)

# ── 6. 解析度改變時，輸出跟著更新 ──
out = q.Output.__new__(q.Output)
out.rect, out.device, out.virt = (0, 0, 2560, 1440), "X", (0, 0, 5120, 1440)
state = {"mons": [mon((0, 0, 2560, 1440), "X"), mon((2560, 0, 2560, 1440), "Y")], "virt": (0, 0, 5120, 1440)}
q.monitor_info = lambda details=True: state["mons"]
out._virtual_desktop = lambda: state["virt"]
check("沒變時回報沒變", out.refresh() is False)
state["mons"], state["virt"] = [mon((0, 0, 3840, 2160), "X"), mon((3840, 0, 2560, 1440), "Y")], (0, 0, 6400, 2160)
check("解析度變了就更新", out.refresh() is True and out.rect == (0, 0, 3840, 2160) and out.virt == (0, 0, 6400, 2160))
state["mons"] = [mon((0, 0, 2560, 1440), "Y")]
check("切換瞬間查不到螢幕時沿用原本的", out.refresh() is False and out.rect == (0, 0, 3840, 2160))
moves = []
out._mouse = lambda flags, dx=0, dy=0: moves.append((dx, dy))
out.move(1.0, 1.0)
check("滑鼠座標用新的解析度換算", moves[-1] == (round(3839 * 65535 / 6399), 65535), f"{moves[-1]}")
out.device = ""
check("不知道是哪個螢幕時不亂動", out.refresh() is False)

# ── 7. 啟動流程：換解析度不重新校正，換螢幕才重新校正；舊校正檔會補上螢幕名稱 ──
calls = []
class FakeVR:
    anchor, problem, hmd_speed, freeze_check, predict = "hmd", None, (0.0, 0.0), True, 0.0
    def close(self): pass
q.open_vr = lambda hand, anchor="hmd", share=None: FakeVR()
q.Output = lambda rect, device="": ("out", tuple(rect), device)
q.run = lambda vr, out, cal, rect, vr2=None: calls.append(("run", out, dict(cal)))
def fake_calibrate(vr, rect, previous):
    calls.append(("calibrate", tuple(rect)))
    return {"monitor": list(rect), "monitor_id": q.TARGET_DEVICE, "anchor": "hmd"}
q.calibrate_keep_p2 = fake_calibrate

q.CALIB_FILE.write_text(json.dumps({"monitor": [0, 0, 2560, 1440], "anchor": "hmd", "aim": [0, 0, -1]}))
q.session((0, 0, 2560, 1440), "right", "hmd", 0, False, device="X")
saved = json.loads(q.CALIB_FILE.read_text())
check("舊校正檔：照用，並補上螢幕名稱", [c[0] for c in calls] == ["run"] and saved.get("monitor_id") == "X" and calls[0][1] == ("out", (0, 0, 2560, 1440), "X"))
calls.clear()
q.session((0, 0, 3840, 2160), "right", "hmd", 0, False, device="X")
check("同一個螢幕換了解析度：不重新校正", [c[0] for c in calls] == ["run"], f"{[c[0] for c in calls]}")
calls.clear()
q.session((0, 0, 3840, 2160), "right", "hmd", 0, False, device="Y")
check("換了螢幕：重新校正", [c[0] for c in calls] == ["calibrate", "run"] and calls[1][2]["monitor_id"] == "Y", f"{[c[0] for c in calls]}")

# ── 8. 主迴圈：解析度改變和前景視窗都有記進事件檔 ──
import importlib
q2 = importlib.reload(q)                       # 還原上面換掉的函式
q2.BASE_DIR, q2.CALIB_FILE, q2.LOOP_HZ, q2.OFFSCREEN_RELOAD = tmp, tmp / "calib.json", 500, None
o = np.array([-0.72, 0.4, -2.5]); u = np.array([1.44, 0, 0]); v = np.array([0, -0.81, 0])
cal = {"o": o.tolist(), "u": u.tolist(), "v": v.tolist(), "aim": [0.0, 0.0, -1.0], "depth": 0.0, "gain": [1.0, 0.0, 1.0, 0.0],
       "monitor": [0, 0, 2560, 1440], "monitor_id": "X", "anchor": "hmd"}
class AimVR:
    problem, hmd_speed = None, (0.0, 0.0)
    def read(self):
        target = o + 0.5 * u + 0.5 * v
        return np.eye(3), np.array([target[0], target[1], 0.0]), {"trigger": False, "grip": False, "a": False, "b": False, "stick": False, "axis": (0.0, 0.0)}
class FakeOut:
    MOUSE = q2.Output.MOUSE
    def __init__(self): self.rect, self.t0, self.cur, self.full, self.refreshed = (0, 0, 2560, 1440), time.perf_counter(), None, True, 0
    def move(self, a, b): self.cur = (float(a), float(b))
    def press(self, act, down): pass
    def key_down(self, vk): return vk == 0x79 and time.perf_counter() - self.t0 > 2.6
    def refresh(self):
        self.refreshed += 1
        if self.refreshed == 1:
            self.rect = (0, 0, 3840, 2160); return True
        return False
    def fullscreen_app(self):
        return time.perf_counter() - self.t0 < 1.3          # 1.3 秒後遊戲被切到背景
    def foreground(self): return ("某個跳出來的視窗", "SomeClass", (100, 100, 800, 600))
fo = FakeOut()
q2.run(AimVR(), fo, cal, (0, 0, 2560, 1440))
events = (tmp / q2.EVENT_FILE_NAME).read_text(encoding="utf-8")
check("準心仍在正中央", fo.cur is not None and abs(fo.cur[0] - 0.5) < 0.002 and abs(fo.cur[1] - 0.5) < 0.002, f"{fo.cur}")
check("解析度改變有記錄", "2560×1440 → 3840×2160" in events)
check("遊戲被切到背景時，記下是哪個視窗在前景", "點擊穩定：啟用（前景不是全螢幕程式）" in events and "某個跳出來的視窗" in events and "SomeClass" in events)
check("每一行都有時間", all(len(line) > 20 and line[:4].isdigit() for line in events.strip().split("\n")))

# ── 9. 找遊戲、裝外掛 ──
lib1, lib2 = tmp / "Steam", tmp / "Games Library"
(lib1 / "steamapps").mkdir(parents=True)
game = lib2 / "steamapps" / "common" / q2.GAME_FOLDER
(game / "BepInEx" / "plugins").mkdir(parents=True)
vdf = lib1 / "steamapps" / "libraryfolders.vdf"
vdf.write_text('"libraryfolders"\n{\n\t"0"\n\t{\n\t\t"path"\t\t"%s"\n\t}\n\t"1"\n\t{\n\t\t"path"\t\t"%s"\n\t}\n}\n'
               % (str(lib1).replace("\\", "\\\\"), str(lib2).replace("\\", "\\\\")), encoding="utf-8")
libs = q2.parse_library_folders(vdf)
check("讀得懂 Steam 的遊戲庫清單", libs == [lib1, lib2], f"{libs}")
check("Windows 路徑的跳脫字元", q2.parse_library_folders.__doc__ is not None and
      [str(p) for p in (lambda t: (vdf.write_text(t, encoding="utf-8"), q2.parse_library_folders(vdf))[1])('"path"\t\t"D:\\\\SteamLibrary"')] == ["D:\\SteamLibrary"])
check("在第二個遊戲庫找到遊戲", q2.find_game(libraries=[lib1, lib2]) == game and q2.find_game(libraries=[lib1]) is None)
(tmp / "plugin" / "v1.1.0-2P").mkdir(parents=True)
(tmp / "plugin" / "v1.1.0-2P" / q2.PLUGIN_DLL).write_bytes(b"dll-2p")
msg = q2.install_plugin("v1.1.0-2P", game)
check("外掛複製進遊戲", (game / "BepInEx" / "plugins" / q2.PLUGIN_DLL).read_bytes() == b"dll-2p" and "v1.1.0-2P" in msg, msg)
def fails_with(text, *args):
    try:
        q2.install_plugin(*args)
    except SystemExit as e:
        return text in str(e)
    return False
check("沒有這個版本時說明有哪些版本", fails_with("v1.1.0-2P", "v9", game))
check("遊戲沒裝 BepInEx 時說明原因", fails_with("BepInEx", "v1.1.0-2P", lib1))
check("找不到遊戲時說明怎麼指定", fails_with("--game-dir", "v1.1.0-2P", tmp / "nowhere"))

print("\n全部通過" if not fails else f"\n有 {len(fails)} 項失敗：{fails}")
sys.exit(1 if fails else 0)
