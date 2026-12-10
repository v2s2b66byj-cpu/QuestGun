"""2P 的離線測試：用假的 VR、假的虛擬手把，檢查 1P 滑鼠輸出不受影響、共享記憶體內容正確、按鍵有送到手把。"""
import json, math, pathlib, struct, sys, tempfile, time
import numpy as np
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import questgun as q

W, H = 2560, 1440
tmp = pathlib.Path(tempfile.mkdtemp())
q.CALIB_FILE = tmp / "calib.json"
q.LOOP_HZ = 500
q.CLICK_STABILIZE = False
q.OFFSCREEN_RELOAD = None

def rb(a_, b_):                       # 把向量 a 轉到 b 的旋轉矩陣
    ax = np.cross(a_, b_); n = np.linalg.norm(ax)
    if n < 1e-9: return np.eye(3)
    ax /= n; th = math.atan2(n, a_ @ b_)
    K = np.array([[0, -ax[2], ax[1]], [ax[2], 0, -ax[0]], [-ax[1], ax[0], 0]])
    return np.eye(3) + math.sin(th) * K + (1 - math.cos(th)) * K @ K

# 一面 144×81 cm 的螢幕，1P 的槍口方向是 aim1，2P 的是 aim2（兩支手把握法不同）
o = np.array([-0.72, 1.4, -2.5]); u = np.array([1.44, 0, 0]); v = np.array([0, -0.81, 0])
aim1 = q.unit(np.array([0.05, -0.45, -0.89])); aim2 = q.unit(np.array([-0.08, -0.40, -0.91]))
n = q.unit(np.cross(u, v))
seat1 = o + 0.3 * u + 0.5 * v + n * 2.4 * (1 if (n @ np.array([0, 0, 1])) > 0 else -1)
seat2 = seat1 + np.array([0.9, 0.0, 0.1])
cal = {"o": o.tolist(), "u": u.tolist(), "v": v.tolist(), "aim": aim1.tolist(), "depth": 0.0,
       "gain": [1.0, 0.0, 1.0, 0.0], "monitor": [0, 0, W, H], "anchor": "hmd"}

class FakeVR:
    def __init__(self, hand, seat, aim, script):
        self.hand, self.seat, self.aim, self.script = hand, seat, aim, script
        self.problem, self.hmd_speed, self.t0 = None, (0.0, 0.0), time.perf_counter()
    def read(self):
        t = time.perf_counter() - self.t0
        st = self.script(t)
        if st is None:
            self.problem = "手把追蹤遺失（測試）"; return None
        self.problem = None
        (x, y), btn = st
        tgt = o + x * u + y * v
        base = dict(trigger=False, grip=False, a=False, b=False, stick=False, axis=(0.0, 0.0)); base.update(btn)
        return rb(self.aim, q.unit(tgt - self.seat)), self.seat, base
    def haptic(self): pass

class FakeOut:
    MOUSE = q.Output.MOUSE
    def __init__(self, stop): self.ev, self.cur, self.t0, self.stop = [], None, time.perf_counter(), stop
    def move(self, a, b): self.cur = (float(a), float(b))
    def press(self, act, down): self.ev.append((act, down))
    def key_down(self, vk): return vk == 0x79 and time.perf_counter() - self.t0 > self.stop
    def fullscreen_app(self): return True

class FakePad:
    ok, error, BUTTONS = True, "", q.VirtualPad.BUTTONS
    def __init__(self): self.ev, self.sticks, self.flushes, self.closed = [], [], 0, False
    def set(self, name, down): self.ev.append((name, down))
    def stick(self, x, y): self.sticks.append((x, y))
    def flush(self): self.flushes += 1
    def close(self): self.closed = True

class SpyShare(q.SharedAim):
    log = []
    def write(self, pos, on_screen):
        super().write(pos, on_screen)
        SpyShare.log.append(struct.unpack_from(self.FMT, self.mm, 0))

fails = []
def check(name, cond, detail=""):
    print(("通過　" if cond else "失敗　") + name + (f"　{detail}" if detail else ""))
    if not cond: fails.append(name)

# ── 1. 2P 校正：假的校正畫面，逐一瞄準十字 ──
class FakeUI:
    cancelled = False
    def __init__(self, rect): self.target = None
    def show(self, text, target=None, color=None): FakeUI.current = target
    def status(self, text): pass
    def pump(self): pass
    def close(self): pass
q.CalibUI = FakeUI
def fake_wait(vr, ui):
    tgt = FakeUI.current
    R = rb(vr.aim, q.unit(o + tgt[0] * u + tgt[1] * v - vr.seat))
    return R, vr.seat
q.wait_trigger = fake_wait
vr2c = FakeVR("left", seat2, aim2, lambda t: ((0.5, 0.5), {}))
cal = q.calibrate_p2(vr2c, (0, 0, W, H), cal)
err = math.degrees(math.acos(float(np.clip(np.array(cal["p2"]["aim"]) @ aim2, -1, 1))))
check("2P 校正算回槍口方向", err < 0.1 and cal["p2"]["hand"] == "left", f"誤差 {err:.3f}°，depth {cal['p2']['depth']:.3f}")
check("2P 校正有寫進校正檔且保留 1P", json.loads(q.CALIB_FILE.read_text())["aim"] == aim1.tolist()
      and "p2" in json.loads(q.CALIB_FILE.read_text()))

# ── 2. 同時運作：1P 指 (0.25,0.30)，2P 指 (0.70,0.60)；2P 在 0.3~0.5 秒扣扳機、0.6~0.7 秒按側握 ──
q.VirtualPad, q.SharedAim = FakePad, SpyShare
pads = []
_orig_init = FakePad.__init__
def _init(self): _orig_init(self); pads.append(self)
FakePad.__init__ = _init
def s1(t): return (0.25, 0.30), {"trigger": 0.2 <= t < 0.25}
def s2(t): return (0.70, 0.60), {"trigger": 0.3 <= t < 0.5, "grip": 0.6 <= t < 0.7}
SpyShare.log = []
out = FakeOut(0.9)
q.run(FakeVR("right", seat1, aim1, s1), out, cal, (0, 0, W, H), FakeVR("left", seat2, aim2, s2))
magic, ver, counter, flags, x, y, _, _ = SpyShare.log[-1]
check("1P 滑鼠位置不受 2P 影響", abs(out.cur[0] - 0.25) < 0.002 and abs(out.cur[1] - 0.30) < 0.002, f"{out.cur}")
check("1P 滑鼠按鍵照常", out.ev == [("left", True), ("left", False)], f"{out.ev}")
check("共享記憶體格式", magic == 0x32504751 and ver == 1 and struct.calcsize(q.SharedAim.FMT) == 32)
check("2P 瞄準點正確", abs(x - 0.70) < 0.002 and abs(y - 0.60) < 0.002 and flags == 3, f"x={x:.4f} y={y:.4f} flags={flags}")
counters = [r[2] for r in SpyShare.log]
check("計數器每次都前進", all(b == a + 1 for a, b in zip(counters, counters[1:])) and len(counters) > 100, f"{len(counters)} 筆")
check("2P 按鍵送到虛擬手把", pads[-1].ev == [("RT", True), ("RT", False), ("LT", True), ("LT", False)], f"{pads[-1].ev}")
check("結束時手把有關閉", pads[-1].closed)

# ── 3. 2P 指到畫面外、追蹤遺失 ──
def s2b(t):
    if 0.3 <= t < 0.5: return None                         # 追蹤遺失
    if t >= 0.6: return (1.30, 0.50), {"trigger": 0.7 <= t < 0.8}   # 指到畫面右邊外面
    return (0.50, 0.50), {"trigger": t < 0.45}             # 扣著扳機時追蹤遺失 → 應該自動放開
SpyShare.log = []; q.OFFSCREEN_RELOAD = "right"
out = FakeOut(0.9)
t_start = time.perf_counter()
q.run(FakeVR("right", seat1, aim1, s1), out, cal, (0, 0, W, H), FakeVR("left", seat2, aim2, s2b))
lost = [r for r in SpyShare.log if r[3] == 0]
last = SpyShare.log[-1]
check("追蹤遺失時旗標歸零但計數器照走", len(lost) > 20, f"{len(lost)} 筆")
check("畫面外：位置夾在邊緣、on_screen 旗標關閉", abs(last[4] - 1.0) < 1e-6 and last[3] == 1, f"x={last[4]:.3f} flags={last[3]}")
check("追蹤遺失自動放開、畫面外扣扳機改送換彈", pads[-1].ev == [("RT", True), ("RT", False), ("LT", True), ("LT", False)], f"{pads[-1].ev}")

# ── 4. 沒有 2P 校正或沒開雙人：完全走原本的路 ──
SpyShare.log = []; n_pads = len(pads)
out = FakeOut(0.3)
q.run(FakeVR("right", seat1, aim1, s1), out, {k: v_ for k, v_ in cal.items() if k != "p2"}, (0, 0, W, H))
check("單人模式不建立手把也不寫共享記憶體", len(pads) == n_pads and not SpyShare.log)

# ── 5. 按鍵設定檢查、搖桿瞄準模式 ──
good = q.valid_p2_bindings({"trigger": "rt", "grip": "lb", "a": "banana", "stick": "start", "zzz": "A"})
check("按鍵設定過濾", good == {"trigger": "RT", "grip": "LB", "stick": "START"}, f"{good}")
q.P2_STICK_AIM = True
out = FakeOut(0.2)
q.run(FakeVR("right", seat1, aim1, s1), out, cal, (0, 0, W, H), FakeVR("left", seat2, aim2, lambda t: ((0.75, 0.25), {})))
sx, sy = pads[-1].sticks[-1]
check("搖桿瞄準模式：左搖桿＝準心位置", abs(sx - 0.5) < 0.01 and abs(sy - 0.5) < 0.01, f"({sx:.3f}, {sy:.3f})")
print("\n全部通過" if not fails else f"\n有 {len(fails)} 項失敗：{fails}")
sys.exit(1 if fails else 0)
