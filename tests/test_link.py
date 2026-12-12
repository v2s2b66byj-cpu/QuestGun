"""頭顯直連（QuestGun Link）的離線測試：用一個假的頭顯在本機收發 UDP，檢查 PC 端的收發、判讀和瞄準。

另外用 g++ 編譯頭顯端的 protocol.h，確認兩邊對封包格式的理解一致（找不到 g++ 就跳過這一項）。
不需要 VR、不需要 Windows。"""
import math, pathlib, shutil, socket, subprocess, sys, tempfile, threading, time, types
import numpy as np
ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import questgun as q

W, H = 2560, 1440
tmp = pathlib.Path(tempfile.mkdtemp())
q.LOOP_HZ = 500
q.CLICK_STABILIZE = False
q.OFFSCREEN_RELOAD = None

fails = []
def check(name, cond, detail=""):
    print(("通過　" if cond else "失敗　") + name + (f"　{detail}" if detail else ""))
    if not cond: fails.append(name)

def rb(a_, b_):                       # 把向量 a 轉到 b 的旋轉矩陣
    ax = np.cross(a_, b_); n = np.linalg.norm(ax)
    if n < 1e-9: return np.eye(3)
    ax /= n; th = math.atan2(n, a_ @ b_)
    K = np.array([[0, -ax[2], ax[1]], [ax[2], 0, -ax[0]], [-ax[1], ax[0], 0]])
    return np.eye(3) + math.sin(th) * K + (1 - math.cos(th)) * K @ K

def mat_quat(R):                      # 旋轉矩陣轉四元數 xyzw
    w = math.sqrt(max(0.0, 1 + R[0, 0] + R[1, 1] + R[2, 2])) / 2
    x = math.sqrt(max(0.0, 1 + R[0, 0] - R[1, 1] - R[2, 2])) / 2
    y = math.sqrt(max(0.0, 1 - R[0, 0] + R[1, 1] - R[2, 2])) / 2
    z = math.sqrt(max(0.0, 1 - R[0, 0] - R[1, 1] + R[2, 2])) / 2
    return [math.copysign(x, R[2, 1] - R[1, 2]), math.copysign(y, R[0, 2] - R[2, 0]), math.copysign(z, R[1, 0] - R[0, 1]), w]

def hand(flags=0, buttons=0, trigger=0.0, squeeze=0.0, stick=(0.0, 0.0), pose=(0, 0, 0, 0, 0, 0, 1)):
    return [flags, buttons, trigger, squeeze, stick[0], stick[1], *pose]

def pack_state(seq, flags, left, right, hmd_speed=(0.0, 0.0), hz=90.0):
    return q.LINK_STATE.pack(q.LINK_MAGIC, 0x10, 1, flags, seq, time.monotonic_ns(), 0, 0, 0, 0, 0, 0, 1,
                             hmd_speed[0], hmd_speed[1], hz, *left, *right)

class FakeHeadset:
    """照頭顯端程式的行為：收到打招呼就開始往那個位址送狀態，3 秒沒再收到就停；震動只記下來。"""
    def __init__(self, script, rate=250.0):
        self.script, self.rate = script, rate
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.settimeout(0.001)
        self.port = self.sock.getsockname()[1]
        self.peer, self.seen, self.hello, self.haptics, self.seq = None, 0.0, None, [], 0
        self.alive, self.muted, self.t0 = True, False, time.perf_counter()
        self.thread = threading.Thread(target=self.loop, daemon=True); self.thread.start()
    def loop(self):
        nxt = time.perf_counter()
        while self.alive:
            try:
                data, addr = self.sock.recvfrom(256)
                if data[:4] == q.LINK_MAGIC and data[4] == 1 and len(data) == q.LINK_HELLO.size:
                    self.peer, self.seen, self.hello = addr, time.perf_counter(), q.LINK_HELLO.unpack(data)
                elif data[:4] == q.LINK_MAGIC and data[4] == 2 and len(data) == q.LINK_HAPTIC.size:
                    self.haptics.append(q.LINK_HAPTIC.unpack(data))
            except (socket.timeout, OSError):
                pass
            now = time.perf_counter()
            if self.peer and now - self.seen > 3.0: self.peer = None
            if self.peer and not self.muted and now >= nxt:
                nxt = now + 1 / self.rate
                self.seq += 1
                flags, left, right, speed = self.script(now - self.t0)
                self.sock.sendto(pack_state(self.seq, flags, left, right, speed), self.peer)
    def close(self):
        self.alive = False; self.thread.join(1.0); self.sock.close()

OK = q.LINK_ACTIVE | q.LINK_POS_VALID | q.LINK_ORI_VALID | q.LINK_POS_TRACKED | 16

# ── 1. 封包大小，以及和頭顯端 C++ 的一致性 ──
check("封包大小", (q.LINK_STATE.size, q.LINK_HELLO.size, q.LINK_HAPTIC.size) == (156, 12, 16),
      f"{q.LINK_STATE.size}／{q.LINK_HELLO.size}／{q.LINK_HAPTIC.size}")
if shutil.which("g++"):
    src = tmp / "proto_check.cpp"
    src.write_text(r'''
#include <cstdio>
#include <cstdlib>
#include <string>
#include <vector>
#include "protocol.h"
static std::vector<uint8_t> unhex(const std::string& s) {
    std::vector<uint8_t> v;
    for (size_t i = 0; i + 1 < s.size(); i += 2) v.push_back((uint8_t)strtol(s.substr(i, 2).c_str(), nullptr, 16));
    return v;
}
int main(int argc, char** argv) {
    qgl::State s;
    s.flags = 0x000B; s.seq = 123456; s.timeNs = 9876543210123LL;
    for (int i = 0; i < 7; ++i) s.hmdPose[i] = 0.5f + i;
    s.hmdLinearSpeed = 0.25f; s.hmdAngularSpeed = 0.75f; s.displayHz = 90.0f;
    for (int h = 0; h < 2; ++h) {
        qgl::HandState& d = s.hands[h];
        d.flags = 0x1F - h; d.buttons = 5 + h; d.trigger = 0.1f + h; d.squeeze = 0.2f + h; d.stickX = -0.3f - h; d.stickY = 0.4f + h;
        for (int i = 0; i < 7; ++i) d.pose[i] = 10.0f * (h + 1) + i;
    }
    uint8_t buf[qgl::kStateSize];
    size_t n = qgl::packState(s, buf);
    printf("%zu ", n);
    for (size_t i = 0; i < n; ++i) printf("%02x", buf[i]);
    auto hello = unhex(argv[1]); qgl::Hello he;
    const bool helloOk = qgl::parseHello(hello.data(), hello.size(), &he);      // 先拆完再印，引數的求值順序沒有保證
    printf("\n%d %d %.4f", helloOk, he.rateHz, he.predictSec);
    auto hap = unhex(argv[2]); qgl::Haptic ha;
    const bool hapticOk = qgl::parseHaptic(hap.data(), hap.size(), &ha);
    printf("\n%d %d %d %.3f %.1f\n", hapticOk, ha.hand, ha.durationMs, ha.amplitude, ha.frequency);
    printf("%d %d\n", qgl::kPort, qgl::packetType(hello.data(), 3));
    return 0;
}
''')
    exe = tmp / "proto_check"
    subprocess.run(["g++", "-std=c++17", "-I", str(ROOT / "link/app/src/main/cpp"), str(src), "-o", str(exe)], check=True)
    hello = q.LINK_HELLO.pack(q.LINK_MAGIC, 1, 1, 90, 0.025)
    haptic = q.LINK_HAPTIC.pack(q.LINK_MAGIC, 2, 1, 40, 0.6, 160.0)
    out = subprocess.run([str(exe), hello.hex(), haptic.hex()], capture_output=True, text=True, check=True).stdout.split("\n")
    size, blob = out[0].split()
    st = q.link_parse(bytes.fromhex(blob))
    good = (int(size) == 156 and st is not None and st["flags"] == 0x0B and st["seq"] == 123456 and st["t_ns"] == 9876543210123
            and np.allclose(st["hmd_pose"], [0.5 + i for i in range(7)]) and np.allclose(st["hmd_speed"], (0.25, 0.75)) and st["hz"] == 90.0)
    for h in range(2):
        d = st["hands"][h]
        good = good and (d["flags"], d["buttons"]) == (0x1F - h, 5 + h) and np.allclose(
            [d["trigger"], d["squeeze"], *d["stick"], *d["pose"]], [0.1 + h, 0.2 + h, -0.3 - h, 0.4 + h] + [10.0 * (h + 1) + i for i in range(7)])
    check("頭顯端 C++ 打包的狀態，PC 端拆得出一樣的值", good)
    check("PC 端的打招呼封包，頭顯端 C++ 讀得懂", out[1] == "1 90 0.0250", out[1])
    check("PC 端的震動封包，頭顯端 C++ 讀得懂", out[2] == "1 1 40 0.600 160.0", out[2])
    check("通訊埠一致，太短的封包會被丟掉", out[3] == f"{q.LINK_PORT} 0", out[3])
else:
    print("跳過　找不到 g++，沒有檢查和頭顯端 C++ 的一致性")

check("不是這個協定的封包會被丟掉", q.link_parse(b"x" * 156) is None and q.link_parse(b"QGL1") is None)
Rt = rb(np.array([0.0, 0.0, -1.0]), q.unit(np.array([0.3, -0.2, -0.9])))
check("四元數轉旋轉矩陣", np.allclose(q.quat_matrix(*mat_quat(Rt)), Rt, atol=1e-9))

# ── 2. 連線：打招呼、收狀態、按鍵判讀、各種不能用的狀況 ──
mode = {"flags": q.LINK_RUNNING | q.LINK_FOCUSED, "right": OK}
def script(t):
    left = hand(OK, buttons=1 | 8, trigger=0.9, squeeze=0.0, stick=(0.0, 0.0), pose=(-0.2, -0.1, -0.4, 0, 0, 0, 1))
    right = hand(mode["right"], buttons=2 | 4, trigger=0.2, squeeze=0.8, stick=(0.25, -0.5), pose=(0.3, -0.1, -0.5, *mat_quat(Rt)))
    return mode["flags"], left, right, (0.01, 0.02)
hs = FakeHeadset(script)
q.LINK_PORT = hs.port
q.select_source("link", "127.0.0.1", 72)
q.CALIB_FILE = tmp / "calib_link.json"
check("切換來源", q.SOURCE == "link" and q.LINK_HOST == "127.0.0.1" and q.LINK_RATE_HZ == 72)
vr = q.open_vr("right")
vr.predict = 0.02
check("open_vr 給的是直連", isinstance(vr, q.LinkVR) and vr.anchor == "link")
time.sleep(0.7)
check("打招呼封包帶著更新率和預測量", hs.hello is not None and hs.hello[3] == 72 and abs(hs.hello[4] - 0.02) < 1e-6, f"{hs.hello}")
R, p, btn = vr.read()
check("右手姿態", np.allclose(R, Rt, atol=1e-6) and np.allclose(p, [0.3, -0.1, -0.5], atol=1e-6))
check("右手按鍵", btn == {"trigger": False, "grip": True, "a": False, "b": True, "stick": True, "axis": (0.25, -0.5)}, f"{btn}")
check("頭顯速度", np.allclose(vr.hmd_speed, (0.01, 0.02)))
vr2 = q.open_vr("left", share=vr)
R2, p2, btn2 = vr2.read()
check("2P 沿用同一條連線，讀到左手", vr2.conn is vr.conn and np.allclose(p2, [-0.2, -0.1, -0.4], atol=1e-6)
      and btn2["trigger"] and btn2["a"] and not btn2["b"] and not btn2["stick"])
for _ in range(5):
    vr.haptic(); time.sleep(0.025)
vr2.haptic(); time.sleep(0.1)
check("震動有送到頭顯，而且分得出左右手", [h[2] for h in hs.haptics] == [1] * 5 + [0] and hs.haptics[0][3] == 40, f"{len(hs.haptics)} 次")
snap = vr.snapshot()
check("除錯快照", snap["anchor"] == "link" and snap["state"]["hands"][1]["buttons"] == 6)

mode["right"] = q.LINK_ACTIVE | q.LINK_POS_VALID | q.LINK_ORI_VALID; time.sleep(0.1)
check("位置只剩推估時判為追蹤遺失", vr.read() is None and "追蹤遺失" in vr.problem, vr.problem)
mode["right"] = 0; time.sleep(0.1)
check("手把沒連上", vr.read() is None and "找不到" in vr.problem, vr.problem)
mode["right"] = OK; mode["flags"] = q.LINK_RUNNING; time.sleep(0.1)
check("程式不在前景", vr.read() is None and "不在前景" in vr.problem, vr.problem)
mode["flags"] = 0; time.sleep(0.1)
check("頭顯待機", vr.read() is None and "沒有在運作" in vr.problem, vr.problem)
mode["flags"] = q.LINK_RUNNING | q.LINK_FOCUSED; time.sleep(0.1)
check("恢復後又讀得到", vr.read() is not None)
hs.muted = True; time.sleep(0.5)
check("頭顯不再送資料時 0.3 秒內停止輸出", vr.read() is None and "收不到" in vr.problem, vr.problem)
hs.muted = False; time.sleep(0.2)
lost_before = vr.conn.lost
hs.seq += 7; time.sleep(0.2)
check("掉包有被數到", vr.conn.lost - lost_before == 7, f"{vr.conn.lost - lost_before}")
vr2.close()
check("2P 關閉不會斷掉 1P 的連線", vr.read() is not None)
vr.close(); hs.close()

# ── 3. 自動尋找（不指定 IP 時用廣播；測試環境不一定收得到廣播，所以只檢查目標清單）──
conn = q.LinkConn("", 90)
targets = conn._targets()
conn.close()
check("沒指定 IP 時會對區域網路廣播", ("255.255.255.255", q.LINK_PORT) in targets and all(t[1] == q.LINK_PORT for t in targets), f"{targets}")

# ── 4. 沒有頭顯時，清楚地結束而不是卡住 ──
dead = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); dead.bind(("127.0.0.1", 0)); q.LINK_PORT = dead.getsockname()[1]
t0 = time.perf_counter()
try:
    q.LinkVR("right", host="127.0.0.1", wait=0.6); msg = None
except SystemExit as e:
    msg = str(e)
check("連不上頭顯時給出原因", msg is not None and "收不到頭顯的資料" in msg and time.perf_counter() - t0 < 2.0, msg)
dead.close()

# ── 5. 整條路：假頭顯送姿態 → 直連輸入 → 主迴圈 → 滑鼠位置 ──
o = np.array([-0.72, 0.4, -2.5]); u = np.array([1.44, 0, 0]); v = np.array([0, -0.81, 0])
aim = q.unit(np.array([0.02, -0.05, -1.0]))                 # 瞄準姿態的前方大致是 -Z
seat = np.array([0.4, -0.2, -0.1])
cal = {"o": o.tolist(), "u": u.tolist(), "v": v.tolist(), "aim": aim.tolist(), "depth": 0.0,
       "gain": [1.0, 0.0, 1.0, 0.0], "monitor": [0, 0, W, H], "anchor": "link"}
def aim_at(x, y): return (*seat, *mat_quat(rb(aim, q.unit(o + x * u + y * v - seat))))
def script2(t):
    right = hand(OK, trigger=0.9 if 0.3 <= t < 0.4 else 0.0, squeeze=0.9 if 0.5 <= t < 0.6 else 0.0, pose=aim_at(0.25, 0.30))
    return q.LINK_RUNNING | q.LINK_FOCUSED, hand(0), right, (0.0, 0.0)
hs = FakeHeadset(script2)
q.LINK_PORT = hs.port

class FakeOut:
    MOUSE = q.Output.MOUSE
    def __init__(self, stop): self.ev, self.cur, self.t0, self.stop = [], None, time.perf_counter(), stop
    def move(self, a, b): self.cur = (float(a), float(b))
    def press(self, act, down): self.ev.append((act, down))
    def key_down(self, vk): return vk == 0x79 and time.perf_counter() - self.t0 > self.stop
    def fullscreen_app(self): return True

vr = q.open_vr("right")
hs.t0 = time.perf_counter()
out = FakeOut(0.9)
q.run(vr, out, cal, (0, 0, W, H))
check("準心落在瞄準的位置", out.cur is not None and abs(out.cur[0] - 0.25) < 0.002 and abs(out.cur[1] - 0.30) < 0.002, f"{out.cur}")
check("扳機和側握送出滑鼠鍵", out.ev == [("left", True), ("left", False), ("right", True), ("right", False)], f"{out.ev}")
vr.close()

# ── 6. 診斷和按鍵測試走直連（Windows 專用的檢查在這裡會回報「檢查時出錯」，不影響直連那一段）──
q.DIAG_FILE = tmp / "diag.txt"
q.BASE_DIR = tmp
report = q.diagnose("right", seconds=1.0)
check("診斷報告有直連的區段", "QuestGun Link（頭顯直連）" in report and "頭顯位址：127.0.0.1" in report
      and "右手把：追蹤正常" in report and "左手把：沒有連上" in report and "遺失 0 包" in report)
hs.t0 = time.perf_counter() - 0.2            # 讓腳本裡 0.3 秒的扳機、0.5 秒的側握落在測試時間內
name = q.button_test("right", seconds=0.8)
text = (tmp / name).read_text(encoding="utf-8")
check("按鍵測試記到扳機和側握", "trigger→left" in text and "grip→right" in text and "類比 {'扳機': 0.9}" in text)
hs.close()

# ── 7. 設定視窗：這裡沒有 tkinter，用假的元件跑一遍建立和關閉，確認新增的欄位有寫回設定 ──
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
check("新設定的預設值是原本的 SteamVR", settings["source"] == "steamvr" and settings["link_host"] == "" and settings["link_rate"] == 90)
settings.update(source="link", link_host=" 192.168.1.50 ")
win = q.SettingsWindow(settings, [(0, 0, W, H)])
check("視窗照設定選到直連", win.source_box.current() == 1)
win.finish("start")
check("關閉視窗時寫回來源和 IP", settings["source"] == "link" and settings["link_host"] == "192.168.1.50" and win.action == "start")
win = q.SettingsWindow(settings, [(0, 0, W, H)]); win.source_box.current(0); win.finish(None)
check("改選 SteamVR 也寫得回去", settings["source"] == "steamvr")
settings["source"] = "link"; q.apply_settings(settings)
check("套用設定會切換來源和校正檔", q.SOURCE == "link" and q.LINK_HOST == "192.168.1.50" and q.CALIB_FILE.name == "questgun_calib_link.json")

q.select_source("steamvr")
check("切回 SteamVR 時用回原本的校正檔", q.SOURCE == "steamvr" and q.CALIB_FILE.name == "questgun_calib.json")

print("\n全部通過" if not fails else f"\n有 {len(fails)} 項失敗：{fails}")
sys.exit(1 if fails else 0)
