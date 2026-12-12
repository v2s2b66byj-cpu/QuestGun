# -*- coding: utf-8 -*-
"""
questgun.py — 把 SteamVR 手把（Quest Touch Pro 等）當成指哪打哪的光槍

原理：讀手把在房間裡的 6DoF 姿態，算出「槍口射線」與電視平面的交點，
      再把交點換成 Windows 絕對座標滑鼠。電視不動，所以站哪裡都指同一點。

需求：Windows、Python 3.9+、SteamVR 已啟動且手把已連線
安裝：pip install openvr numpy
用法：
    python questgun.py                  不帶參數：開啟設定視窗（打包成 exe 後雙擊也是這個）
    python questgun.py --calibrate      第一次使用，或頭顯被移動過之後
    python questgun.py --monitor 1      帶任何參數：不開視窗，直接沿用上次的校正執行（不給 --monitor 就自動選最大的螢幕）
    python questgun.py --hand left      改用左手把
    python questgun.py --list-monitors  列出螢幕編號（電視不是主螢幕時用 --monitor N）
    python questgun.py --selftest       不需要 VR，只用模擬資料檢查數學
    python questgun.py --diagnose       檢查 SteamVR、頭顯連線、程式負擔、網路與防火牆
    python questgun.py --two-player     雙人模式：另一支手把當 2P（設定視窗裡也有開關）
    python questgun.py --calibrate-p2   重做 2P 的瞄準校正（1P 的校正不動）
    python questgun.py --source link    手把資料改由頭顯裡的 QuestGun Link 直接送來，不需要 SteamVR（設定視窗裡也能選）
直連模式（--source link）不需要 openvr 套件，但要先在頭顯裡安裝並開啟 QuestGun Link（原始碼在 link 資料夾，用 BuildLink.bat 編譯）
雙人模式另外需要：pip install vgamepad（會一併安裝 ViGEmBus 虛擬手把驅動），以及 2P 版的遊戲外掛
執行中的鍵盤熱鍵：F8 暫停／恢復　F9 重新校正　F10 結束
執行中微調準心：按住搖桿（R3）3 秒進入調整模式，推搖桿移動準心，再按住 3 秒存檔並退出
"""
import argparse
import collections
import ctypes
import json
import math
import struct
import sys
import time
from pathlib import Path

import numpy as np

# ───────────────────────── 可調整的設定 ─────────────────────────
# 手把按鍵 → 輸出。可用 "left" / "right" / "middle"（滑鼠鍵）或 "key:名稱"（見 SCANCODES）
BINDINGS = {
    "trigger": "left",    # 扳機 = 開槍
    "grip":    "right",   # 側握鍵 = 右鍵（多數遊戲的換彈／副武器）
    "a":       "middle",  # A / X 鍵
    "b":       "right",   # B / Y 鍵 = 滑鼠右鍵（原本是鍵盤 1；要玩 MAME 需要開始鍵時改回 "key:1"）
    "stick":   "key:5",   # 短按搖桿 = MAME 的投幣（長按 3 秒是進出準心調整模式，不會投幣）
}
OFFSCREEN_RELOAD = "right"   # 指向螢幕外扣扳機時改送這個鍵（畫面外換彈）；設成 None 則關閉
SMOOTH_MIN_CUTOFF = 1.0      # 越小越穩但靜止時越「黏」
SMOOTH_BETA = 10.0           # 越大快速甩槍時越跟手
LOOP_HZ = 240
MIN_AIM_DISTANCE = 0.8       # 校正槍口方向時，手把至少要離螢幕這麼遠（公尺）
MAX_AIM_SPREAD = 8.0         # 各發方向的一致性超過這個角度就要求重做（度）
AIM_TARGETS = [(0.5, 0.5), (0.15, 0.2), (0.85, 0.2), (0.85, 0.8), (0.15, 0.8)]   # 瞄準校正用的十字位置
AIM_PASSES = 2               # 每個十字打幾輪
AIM_ADJUST_DEG_PER_SEC = 8.0 # 準心調整模式中，搖桿推到底每秒移動幾度
ADJUST_HOLD_SEC = 3.0        # 按住搖桿（R3）這麼久：進入準心調整模式；再按住這麼久：存檔並退出
ADJUST_IDLE_EXIT_SEC = 30.0  # 調整模式中這麼久沒推搖桿，就自動存檔並退出，避免忘記關
HABIT_CORRECTION = False     # 瞄準習慣修正：預設關閉。開了會依校正者的習慣縮放準心移動，換人玩就不準
TV_DIAGONAL_INCH = None      # 電視對角線吋數；可用 --tv-inch 指定，校正時會核對量到的螢幕大小
# 打包成 exe 之後 __file__ 會指向暫存資料夾，所以設定和校正檔要放在 exe 旁邊
BASE_DIR = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).parent
CALIB_FILE = BASE_DIR / "questgun_calib.json"
SETTINGS_FILE = BASE_DIR / "questgun_settings.json"
# 點擊穩定：扣扳機的瞬間手會晃，游標一動 Windows 就把「點一下」當成「拖曳」，圖示就點不開
CLICK_STABILIZE = True       # 按下滑鼠鍵時，把游標固定在按下前一瞬間的位置，直到放開或明顯移動
CLICK_STABILIZE_IN_FULLSCREEN = False   # 前景是全螢幕程式（遊戲）時是否也套用。實測在遊戲裡會讓開槍不順，所以預設不套用
CLICK_LOOKBACK = 0.06        # 取按下前多少秒的位置（避開扣扳機造成的晃動）
CLICK_RADIUS = 0.025         # 按住時移動超過螢幕高度的這個比例，就視為要拖曳，游標恢復跟隨
CLICK_MAX_FREEZE = 0.6       # 最多固定多少秒，超過就恢復跟隨（長按連射、拖曳不受影響）
CLICK_REPEAT_WINDOW = 0.6    # 這段時間內在同一處再按一次，沿用上次的位置（讓連點兩下能成立）
TRIGGER_POINT = 0.5          # 扳機（和側握鍵）按到多深算按下，0~1。越小越靈敏
TRIGGER_RELEASE_GAP = 0.15   # 放回多少才算放開。原本是按到 0.7、放到 0.3，連按時行程太長
SENS_X, SENS_Y = 1.0, 1.0    # 準心移動幅度（以螢幕中心為基準放大或縮小），由設定視窗調整
# 雙人模式（2P）：另一支手把當第二把槍。瞄準點寫進共享記憶體給遊戲外掛讀，按鍵則送到虛擬 Xbox 手把
P2_SHARE_NAME = "QuestGun_P2"   # 共享記憶體的名稱，要和遊戲外掛裡的一致
P2_BINDINGS = {                 # 2P 手把按鍵 → 虛擬 Xbox 手把的按鍵（名稱見 VirtualPad.BUTTONS，另有 "RT"、"LT"）
    "trigger": "RT",            # 扳機 = 開槍（遊戲的 2P 手把配置：開槍是 RT 或 A）
    "grip":    "LT",            # 側握鍵 = 換彈（遊戲配置：換彈是 LT 或 B）
    "a":       "A",             # X / A 鍵 = 確認、復活
    "b":       "X",             # Y / B 鍵 = 買接關幣（遊戲配置：X）
    "stick":   "START",         # 按搖桿 = START（加入遊戲、暫停）
}
P2_STICK_AIM = False            # 同時把 2P 準心位置送到虛擬手把的左搖桿（給光槍軸吃搖桿軸的模擬器用；死亡鬼屋 重製版不要開）
DPI_STATUS = "還沒有設定"          # win_setup() 之後是實際結果，診斷會顯示
TARGET_DEVICE = ""              # 目前使用的螢幕在 Windows 裡的裝置名稱（例如 \\.\DISPLAY1）。校正檔用它認螢幕
MONITOR_SETTING = "auto"        # "auto"：自動選最大的螢幕；數字：螢幕編號
EVENT_FILE_NAME = "questgun_events.txt"

# 手把資料來源。"steamvr"：經串流程式進 SteamVR（原本的做法）；"link"：頭顯裡的 QuestGun Link 直接用 UDP 送來
SOURCE = "steamvr"
LINK_HOST = ""                  # 頭顯的 IP。留空就在區域網路上自動尋找
LINK_RATE_HZ = 90               # 請頭顯用這個更新率送資料（頭顯不支援時會用最接近的）
LINK_PORT = 28570               # 要和頭顯端 protocol.h 的 kPort 一致
SCANCODES = {"1": 0x02, "2": 0x03, "5": 0x06, "6": 0x07, "enter": 0x1C,
             "esc": 0x01, "space": 0x39, "tab": 0x0F}


# ───────────────────────── 純數學（不依賴 VR 或 Windows） ─────────────────────────
def unit(v):
    return v / np.linalg.norm(v)


def fit_screen(tl, tr, br, bl):
    """用四個角點擬合螢幕平行四邊形：螢幕上的點 = o + s*u + t*v（s 向右、t 向下，0~1）。
    回傳 (o, u, v, 最大殘差公尺)。殘差大代表四個角量得不一致。"""
    A = np.array([[1, 0, 0], [1, 1, 0], [1, 1, 1], [1, 0, 1]], float)
    P = np.array([tl, tr, br, bl], float)
    X, *_ = np.linalg.lstsq(A, P, rcond=None)
    return X[0], X[1], X[2], float(np.linalg.norm(A @ X - P, axis=1).max())


def shift_plane(o, u, v, depth):
    """把螢幕平面沿法線往「遠離玩家」的方向推 depth 公尺（補償碰角落時手把原點離螢幕的距離）。"""
    return o + unit(np.cross(u, v)) * depth, u, v


def intersect(o, u, v, p, d):
    """射線 p + λd 與螢幕平面的交點，回傳 (s, t)；背對螢幕或平行時回傳 None。"""
    try:
        s, t, lam = np.linalg.solve(np.column_stack([u, v, -d]), p - o)
    except np.linalg.LinAlgError:
        return None
    return (s, t) if lam > 0 else None


def solve_aim(samples, o, u, v):
    """由「瞄準已知目標」的樣本求出手把座標系裡的槍口方向，並順便估計平面深度修正。
    samples: [(R, p, (s, t)), ...]　R 為手把旋轉矩陣、p 為位置、(s,t) 為當時瞄準的目標。
    作法：正確的深度會讓不同座位量到的槍口方向彼此一致，所以對深度做一維搜尋取最一致者。
    回傳 (aim 單位向量, depth 公尺, 一致性誤差角度)。"""
    def evaluate(depth):
        o2 = shift_plane(o, u, v, depth)[0]
        dirs = np.array([R.T @ unit(o2 + s * u + t * v - p) for R, p, (s, t) in samples])
        mean = unit(dirs.mean(axis=0))
        ang = np.degrees(np.arccos(np.clip(dirs @ mean, -1, 1)))
        return mean, float(np.sqrt((ang ** 2).mean()))

    # 只有在樣本來自夠分散的位置時，深度才估得出來；否則維持 0
    lateral = [float((p - o) @ unit(u)) for _, p, _ in samples]
    depth = 0.0
    if max(lateral) - min(lateral) > 0.6:
        depth = min(np.arange(-0.03, 0.15, 0.002), key=lambda d: evaluate(d)[1])
    aim, spread = evaluate(depth)
    return aim, float(depth), spread


def fit_gain(samples, o, u, v, aim):
    """瞄準習慣修正。沒有準星時，人指向偏離中央的目標常會多轉或少轉一點，而且很規律。
    這裡用校正時的落點，對左右、上下各擬合一條直線：修正後 = a * 落點 + b。
    回傳 ([ax, bx, ay, by], 修正前平均誤差, 修正後平均誤差)，誤差以螢幕寬高的比例為單位的向量長度。"""
    identity = [1.0, 0.0, 1.0, 0.0]
    hits = [intersect(o, u, v, p, R @ aim) for R, p, _ in samples]
    if any(h is None for h in hits):
        return identity, None, None
    hits, tg = np.array(hits), np.array([t for _, _, t in samples])
    size = np.array([np.linalg.norm(u), np.linalg.norm(v)])
    err = lambda h: float(np.linalg.norm((h - tg) * size, axis=1).mean())
    gain = []
    for ax in (0, 1):
        if np.ptp(tg[:, ax]) < 0.3:           # 目標在這個方向上分得不夠開，不修正
            gain += [1.0, 0.0]
            continue
        (a, b), *_ = np.linalg.lstsq(np.column_stack([hits[:, ax], np.ones(len(hits))]), tg[:, ax], rcond=None)
        gain += [float(a), float(b)] if 0.6 <= a <= 1.5 else [1.0, 0.0]
    before, after = err(hits), err(apply_gain(gain, hits))
    # 只有在修正能把誤差減半以上時才採用；否則代表各發本身不夠一致，硬套修正只會讓手感變怪
    return (gain, before, after) if after < 0.5 * before else (identity, before, before)


def nudge_aim(aim, right, up):
    """把槍口方向往右、往上轉一點（弧度）。準心會跟著往同一個方向移動。"""
    ref = np.array([0.0, 1.0, 0.0]) if abs(aim[1]) < 0.95 else np.array([0.0, 0.0, -1.0])
    r = unit(np.cross(aim, ref))
    return unit(aim + right * r + up * np.cross(r, aim))


def apply_gain(gain, st):
    st = np.asarray(st, float)
    return st * [gain[0], gain[2]] + [gain[1], gain[3]]


class OneEuro:
    """One Euro 濾波器：靜止時強力去抖，快速移動時幾乎不延遲。"""

    def __init__(self, min_cutoff, beta, d_cutoff=1.0):
        self.min_cutoff, self.beta, self.d_cutoff = min_cutoff, beta, d_cutoff
        self.x = self.dx = self.t = None

    @staticmethod
    def _alpha(cutoff, dt):
        tau = 1.0 / (2 * math.pi * cutoff)
        return 1.0 / (1.0 + tau / dt)

    def __call__(self, x, t):
        x = np.asarray(x, float)
        if self.x is None or t - self.t > 0.25:      # 第一筆，或中斷過久就重置
            self.x, self.dx, self.t = x, np.zeros_like(x), t
            return x
        dt = max(t - self.t, 1e-4)
        dx = (x - self.x) / dt
        self.dx += self._alpha(self.d_cutoff, dt) * (dx - self.dx)
        cutoff = self.min_cutoff + self.beta * float(np.linalg.norm(self.dx))
        self.x = self.x + self._alpha(cutoff, dt) * (x - self.x)
        self.t = t
        return self.x


# ───────────────────────── SteamVR ─────────────────────────
class VR:
    def __init__(self, hand, anchor="hmd", share=None):
        import openvr
        self.ovr = openvr
        self.hand = hand
        self._owner = share is None           # 2P 的手把沿用 1P 已經開好的 SteamVR 連線（share），不重複連線
        self.anchor = anchor                  # "hmd"：以固定放著的頭顯為基準；"room"：以房間座標為基準
        self.problem = None                   # read() 回傳 None 時的原因
        self.hmd_speed = (0.0, 0.0)           # 頭顯的線速度（m/s）與角速度（rad/s）
        self.freeze_check = True
        self._hmd_key, self._hmd_changed = None, time.perf_counter()
        if share is not None:
            self.sys = share.sys
        else:
            try:
                self.sys = openvr.init(openvr.VRApplication_Background)
            except openvr.OpenVRError as e:
                detail = f"（{e}）" if str(e) else ""
                sys.exit(f"連不上 SteamVR{detail}。請先啟動 SteamVR，並確認頭顯已經連上。")
        self.role = (openvr.TrackedControllerRole_LeftHand if hand == "left"
                     else openvr.TrackedControllerRole_RightHand)
        self.poses = (openvr.TrackedDevicePose_t * openvr.k_unMaxTrackedDeviceCount)()
        self.predict = 0.0
        self._held = {"trigger": False, "grip": False}

    def _analog(self, name, value, bit):
        """類比鍵加遲滯：超過觸發點才算按下，退回到觸發點以下一小段才算放開，避免在門檻附近抖動連發。
        兩個門檻靠得越近、觸發點越淺，連按時手指需要移動的行程越短，連射就越快。"""
        if value <= 0.0 and bit:              # 沒有回報類比值的裝置，只看按鍵位元
            value = 1.0
        if value > TRIGGER_POINT:
            self._held[name] = True
        elif value < max(TRIGGER_POINT - TRIGGER_RELEASE_GAP, 0.05):
            self._held[name] = False
        return self._held[name]

    def read(self):
        """回傳 (R 3x3, p 3, 按鍵 dict)；追蹤不可靠時回傳 None，原因放在 self.problem。

        anchor 為 "hmd" 時，回傳的是手把「相對於頭顯」的姿態。Quest 重設追蹤原點時，頭顯和手把的
        座標會一起變，相對姿態不受影響；所以只要頭顯實體沒被移動，校正就一直有效。"""
        ovr = self.ovr
        self.problem = None
        idx = self.sys.getTrackedDeviceIndexForControllerRole(self.role)
        if idx == ovr.k_unTrackedDeviceIndexInvalid:
            self.problem = "SteamVR 裡找不到手把"
            return None
        self.sys.getDeviceToAbsoluteTrackingPose(ovr.TrackingUniverseRawAndUncalibrated, self.predict, self.poses)
        to_np = lambda h: np.array([[h.m[r][c] for c in range(4)] for r in range(3)], float)
        pose = self.poses[idx]
        if not pose.bPoseIsValid or pose.eTrackingResult != ovr.TrackingResult_Running_OK:
            self.problem = f"手把追蹤遺失（狀態碼 {int(pose.eTrackingResult)}）"
            return None
        M = to_np(pose.mDeviceToAbsoluteTracking)
        if self.anchor == "hmd":
            hp = self.poses[ovr.k_unTrackedDeviceIndex_Hmd]
            if not hp.bPoseIsValid or hp.eTrackingResult != ovr.TrackingResult_Running_OK:
                self.problem = f"頭顯追蹤遺失，鏡頭可能被擋住（狀態碼 {int(hp.eTrackingResult)}）"
                return None
            H = to_np(hp.mDeviceToAbsoluteTracking)
            now, key = time.perf_counter(), H.tobytes()
            if key != self._hmd_key:
                self._hmd_key, self._hmd_changed = key, now
            elif self.freeze_check and now - self._hmd_changed > 1.5:
                self.problem = "頭顯的位置資料停住了，多半是進入待機"
                return None
            self.hmd_speed = (float(np.linalg.norm(list(hp.vVelocity.v))),
                              float(np.linalg.norm(list(hp.vAngularVelocity.v))))
            Rh, ph = H[:, :3], H[:, 3]
            M = np.column_stack([Rh.T @ M[:, :3], Rh.T @ (M[:, 3] - ph)])
        ok, st = self.sys.getControllerState(idx)
        bits = st.ulButtonPressed if ok else 0
        bit = lambda b: bool(bits >> b & 1)
        btn = {
            "trigger": self._analog("trigger", st.rAxis[1].x, bit(ovr.k_EButton_SteamVR_Trigger)),
            "grip":    self._analog("grip", st.rAxis[2].x, bit(ovr.k_EButton_Grip)),
            "a":       bit(ovr.k_EButton_A),
            "b":       bit(ovr.k_EButton_ApplicationMenu),
            "stick":   bit(ovr.k_EButton_SteamVR_Touchpad),
            "axis":    (float(st.rAxis[0].x), float(st.rAxis[0].y)),   # 搖桿位置，-1 到 1
        }
        return M[:, :3], M[:, 3], btn

    def haptic(self):
        """讓手把短震一下（每次呼叫只有幾毫秒，要連續呼叫才有感覺）。"""
        try:
            idx = self.sys.getTrackedDeviceIndexForControllerRole(self.role)
            if idx != self.ovr.k_unTrackedDeviceIndexInvalid:
                self.sys.triggerHapticPulse(idx, 0, 3000)
        except Exception:
            pass

    def snapshot(self):
        """除錯用：記下頭顯與手把在兩種追蹤座標系裡的姿態，以及座標系的歸零矩陣。"""
        ovr, out = self.ovr, {}
        mat = lambda h: [[h.m[r][c] for c in range(4)] for r in range(3)]
        idx = self.sys.getTrackedDeviceIndexForControllerRole(self.role)
        for name, uni in (("standing", ovr.TrackingUniverseStanding),
                          ("raw", ovr.TrackingUniverseRawAndUncalibrated)):
            poses = (ovr.TrackedDevicePose_t * ovr.k_unMaxTrackedDeviceCount)()
            self.sys.getDeviceToAbsoluteTrackingPose(uni, 0.0, poses)
            for dev, i in (("hmd", 0), ("ctrl", idx)):
                if i != ovr.k_unTrackedDeviceIndexInvalid and poses[i].bPoseIsValid:
                    out[f"{dev}_{name}"] = mat(poses[i].mDeviceToAbsoluteTracking)
                    out[f"{dev}_result"] = int(poses[i].eTrackingResult)
                    out[f"{dev}_vel"] = [list(poses[i].vVelocity.v), list(poses[i].vAngularVelocity.v)]
        out["anchor"] = self.anchor
        out["hmd_activity"] = int(self.sys.getTrackedDeviceActivityLevel(ovr.k_unTrackedDeviceIndex_Hmd))
        out["zero_raw_to_standing"] = mat(self.sys.getRawZeroPoseToStandingAbsoluteTrackingPose())
        out["zero_seated_to_standing"] = mat(self.sys.getSeatedZeroPoseToStandingAbsoluteTrackingPose())
        if idx != ovr.k_unTrackedDeviceIndexInvalid:
            for key, prop in (("model", ovr.Prop_ModelNumber_String), ("system", ovr.Prop_TrackingSystemName_String),
                              ("type", ovr.Prop_ControllerType_String)):
                try:
                    out[key] = self.sys.getStringTrackedDeviceProperty(idx, prop)
                except Exception as e:
                    out[key] = repr(e)
        return out

    def close(self):
        if self._owner:
            self.ovr.shutdown()


# ───────────────────────── QuestGun Link（頭顯直連，不經過 SteamVR） ─────────────────────────
# 封包格式和頭顯端的 link/app/src/main/cpp/protocol.h 一致：小端序、沒有填充
LINK_MAGIC = b"QGL1"
LINK_STATE = struct.Struct("<4sBBHIq7f2ff" + "HHffff7f" * 2)    # 頭顯 → PC，156 位元組
LINK_HELLO = struct.Struct("<4sBBHf")                           # PC → 頭顯：請把狀態送給我（更新率、預測秒數）
LINK_HAPTIC = struct.Struct("<4sBBHff")                         # PC → 頭顯：震動（哪隻手、毫秒、強度、頻率）
LINK_RUNNING, LINK_FOCUSED = 1, 2                               # 狀態旗標
LINK_ACTIVE, LINK_POS_VALID, LINK_ORI_VALID, LINK_POS_TRACKED = 1, 2, 4, 8   # 手把旗標
LINK_BUTTONS = {1: "A/X", 2: "B/Y", 4: "搖桿", 8: "選單"}


def link_parse(data):
    """把頭顯送來的一包狀態拆成 dict；不是這個協定的封包回傳 None。"""
    if len(data) != LINK_STATE.size or data[:4] != LINK_MAGIC:
        return None
    f = LINK_STATE.unpack(data)
    if f[1] != 0x10 or f[2] != 1:
        return None
    st = {"flags": f[3], "seq": f[4], "t_ns": f[5], "hmd_pose": list(f[6:13]),
          "hmd_speed": (f[13], f[14]), "hz": f[15], "hands": []}
    for i in (16, 29):                           # 左手、右手
        st["hands"].append({"flags": f[i], "buttons": f[i + 1], "trigger": f[i + 2], "squeeze": f[i + 3],
                            "stick": (f[i + 4], f[i + 5]), "pose": list(f[i + 6:i + 13])})
    return st


def quat_matrix(x, y, z, w):
    """四元數（xyzw）轉成 3x3 旋轉矩陣。"""
    n = math.sqrt(x * x + y * y + z * z + w * w) or 1.0
    x, y, z, w = x / n, y / n, z / n, w / n
    return np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                     [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                     [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]], float)


class LinkConn:
    """和頭顯裡的 QuestGun Link 之間的 UDP 連線。

    背景執行緒每 0.5 秒向頭顯打一次招呼，並持續收狀態；主迴圈只拿最新的一包。
    連線由 PC 主動發起，頭顯是回覆到同一個埠，所以不需要另外開防火牆規則。"""

    def __init__(self, host="", rate_hz=90, port=None):
        import socket
        import threading
        self.socket = socket
        self.host, self.port = str(host or "").strip(), int(port or LINK_PORT)
        self.rate_hz, self.predict = int(rate_hz), 0.0
        self.peer, self.latest, self.last_rx = None, None, 0.0
        self.count, self.lost, self._last_seq = 0, 0, None
        self.arrivals = collections.deque(maxlen=4000)     # 每一包到達的時間，診斷用
        self.lock = threading.Lock()
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        self.sock.settimeout(0.1)
        self.alive = True
        self.thread = threading.Thread(target=self._loop, name="questgun-link", daemon=True)
        self.thread.start()

    def _targets(self):
        if self.peer is not None:
            return [self.peer]
        if self.host:
            return [(self.host, self.port)]
        addrs = {"255.255.255.255"}                        # 沒指定 IP：對每張網路卡所在的網段廣播
        try:
            for ip in self.socket.gethostbyname_ex(self.socket.gethostname())[2]:
                if not ip.startswith("127."):
                    addrs.add(ip.rsplit(".", 1)[0] + ".255")
        except OSError:
            pass
        return [(a, self.port) for a in sorted(addrs)]

    def _loop(self):
        next_hello = 0.0
        while self.alive:
            now = time.perf_counter()
            if now >= next_hello:
                next_hello = now + 0.5
                if self.peer is not None and now - self.last_rx > 3.0:
                    self.peer = None                       # 太久沒收到：頭顯可能換了 IP，重新尋找
                hello = LINK_HELLO.pack(LINK_MAGIC, 1, 1, max(0, min(self.rate_hz, 65535)), float(self.predict))
                for target in self._targets():
                    try:
                        self.sock.sendto(hello, target)
                    except OSError:
                        pass
            try:
                data, addr = self.sock.recvfrom(1024)
            except self.socket.timeout:
                continue
            except OSError:                                # Windows：對方沒在聽的時候會回報連線被重設；或還沒送出過任何封包
                if self.alive:
                    time.sleep(0.05)
                continue
            st = link_parse(data)
            if st is None:
                continue
            now = time.perf_counter()
            with self.lock:
                if self._last_seq is not None and 0 < st["seq"] - self._last_seq < 1000:
                    self.lost += st["seq"] - self._last_seq - 1
                self._last_seq = st["seq"]
                self.count += 1
                self.arrivals.append(now)
                self.latest, self.last_rx, self.peer = st, now, addr

    def get(self):
        """回傳（最新的狀態, 它是幾秒前收到的）；還沒收到過就是 (None, 無限大)。"""
        with self.lock:
            if self.latest is None:
                return None, float("inf")
            return self.latest, time.perf_counter() - self.last_rx

    def send(self, packet):
        target = self.peer
        if target is not None:
            try:
                self.sock.sendto(packet, target)
            except OSError:
                pass

    def close(self):
        self.alive = False
        try:
            self.sock.close()
        except OSError:
            pass
        self.thread.join(timeout=1.0)


class LinkVR:
    """和 VR 類別同一套介面，但資料直接來自頭顯裡的 QuestGun Link，不需要 SteamVR 和串流程式。

    回傳的是手把「瞄準姿態」相對於頭顯的位置和方向，由頭顯算好再送過來。座標定義和 SteamVR 的不同，
    所以兩種來源各有自己的校正檔。"""
    _analog = VR._analog

    def __init__(self, hand, anchor="link", share=None, host=None, rate_hz=None, wait=4.0):
        self.hand, self.index = hand, (0 if hand == "left" else 1)
        self.anchor = "link"                  # 校正檔用這個值分辨是哪一種來源量的
        self._owner = share is None           # 2P 的手把沿用 1P 的連線
        self.problem = None
        self.hmd_speed = (0.0, 0.0)
        self.freeze_check = True              # 直連時用「多久沒收到資料」判斷，這個開關沒有作用
        self._held = {"trigger": False, "grip": False}
        self._last_buzz = 0.0
        if share is not None:
            self.conn = share.conn
            return
        self.conn = LinkConn(LINK_HOST if host is None else host, LINK_RATE_HZ if rate_hz is None else rate_hz)
        deadline = time.perf_counter() + wait
        while self.conn.get()[0] is None and time.perf_counter() < deadline:
            time.sleep(0.05)
        if self.conn.get()[0] is None:
            where = self.conn.host or "區域網路上"
            self.conn.close()
            sys.exit(f"收不到頭顯的資料（找的是 {where}）。請確認頭顯裡的 QuestGun Link 開著、"
                     "頭顯和電腦在同一個網路；自動找不到的話，在設定視窗填入頭顯的 IP。")

    @property
    def predict(self):
        return self.conn.predict

    @predict.setter
    def predict(self, seconds):
        self.conn.predict = float(seconds)

    def read(self):
        """回傳 (R 3x3, p 3, 按鍵 dict)；資料不可靠時回傳 None，原因放在 self.problem。"""
        self.problem = None
        st, age = self.conn.get()
        if st is None or age > 0.3:
            self.problem = "收不到頭顯的資料（QuestGun Link 沒開著，或網路中斷）"
            return None
        if not st["flags"] & LINK_RUNNING:
            self.problem = "頭顯裡的 QuestGun Link 沒有在運作（頭顯待機了，或程式被切到背景）"
            return None
        if not st["flags"] & LINK_FOCUSED:
            self.problem = "頭顯裡的 QuestGun Link 不在前景（頭顯裡可能開著選單）"
            return None
        h = st["hands"][self.index]
        if not h["flags"] & LINK_ACTIVE:
            self.problem = "頭顯找不到這支手把"
            return None
        need = LINK_POS_VALID | LINK_ORI_VALID | LINK_POS_TRACKED
        if (h["flags"] & need) != need:
            self.problem = f"手把追蹤遺失（狀態碼 {h['flags']:#04x}）"
            return None
        self.hmd_speed = st["hmd_speed"]
        pose, b = h["pose"], h["buttons"]
        btn = {
            "trigger": self._analog("trigger", h["trigger"], False),
            "grip":    self._analog("grip", h["squeeze"], False),
            "a":       bool(b & 1),
            "b":       bool(b & 2),
            "stick":   bool(b & 4),
            "axis":    (float(h["stick"][0]), float(h["stick"][1])),
        }
        return quat_matrix(*pose[3:]), np.array(pose[:3], float), btn

    def haptic(self):
        """讓手把短震一下。主迴圈會連續呼叫，這裡每 20 毫秒送一次 40 毫秒的震動，接起來就是連續的。"""
        now = time.perf_counter()
        if now - self._last_buzz >= 0.02:
            self._last_buzz = now
            self.conn.send(LINK_HAPTIC.pack(LINK_MAGIC, 2, self.index, 40, 0.6, 0.0))

    def snapshot(self):
        """除錯用：記下頭顯送來的原始狀態。"""
        st, age = self.conn.get()
        return {"anchor": self.anchor, "source": "link", "age": None if st is None else age,
                "peer": list(self.conn.peer) if self.conn.peer else None, "state": st}

    def close(self):
        if self._owner:
            self.conn.close()


def open_vr(hand, anchor="hmd", share=None):
    """依目前選的資料來源，開 SteamVR 或頭顯直連。"""
    if SOURCE == "link":
        return LinkVR(hand, share=share)
    return VR(hand, anchor, share=share)


def select_source(source, host="", rate_hz=None):
    """切換手把資料來源。兩種來源的座標定義不同，所以各用各的校正檔。"""
    global SOURCE, LINK_HOST, LINK_RATE_HZ, CALIB_FILE
    SOURCE = "link" if source == "link" else "steamvr"
    LINK_HOST = str(host or "").strip()
    try:
        LINK_RATE_HZ = int(rate_hz) if rate_hz else LINK_RATE_HZ
    except (TypeError, ValueError):
        pass
    CALIB_FILE = BASE_DIR / ("questgun_calib_link.json" if SOURCE == "link" else "questgun_calib.json")


# ───────────────────────── Windows 輸入與螢幕 ─────────────────────────
def log_event(text):
    """印出一行訊息，同時附上時間寫進 questgun_events.txt。事後要查「剛才發生了什麼」時看這個檔。"""
    print(text)
    try:
        path = BASE_DIR / EVENT_FILE_NAME
        if path.exists() and path.stat().st_size > 300_000:        # 太大就只留後半
            path.write_text(path.read_text(encoding="utf-8", errors="replace")[-150_000:], encoding="utf-8")
        with path.open("a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')}　{text}\n")
    except Exception:
        pass


def win_setup():
    """要求 Windows 讓這支程式用實體像素看螢幕。沒有這一步，縮放 150% 的 4K 螢幕會被回報成 2560×1440。"""
    global DPI_STATUS
    u = ctypes.windll.user32
    done = False
    try:
        u.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
        u.SetProcessDpiAwarenessContext.restype = ctypes.c_int
        done = bool(u.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)))    # 每個螢幕各自計算（第 2 版），Windows 10 1703 起
    except Exception:
        pass
    if not done:
        try:
            done = ctypes.windll.shcore.SetProcessDpiAwareness(2) == 0       # 舊一點的 Windows
        except Exception:
            pass
    if not done:
        try:
            u.SetProcessDPIAware()
        except Exception:
            pass
    try:
        level = ctypes.c_int(-1)
        get = ctypes.windll.shcore.GetProcessDpiAwareness
        get.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_int)]
        get(None, ctypes.byref(level))
        DPI_STATUS = {0: "沒有生效：座標被 Windows 的縮放比例換算過", 1: "部分生效：以主螢幕的縮放比例為準",
                      2: "已生效：每個螢幕都用實體像素"}.get(level.value, f"未知（{level.value}）")
    except Exception:
        DPI_STATUS = "無法查詢"
    ctypes.windll.winmm.timeBeginPeriod(1)               # 讓 sleep 精度到 1ms


# Windows 的結構。欄位都用固定寬度的型別，這樣在哪個平台算出來的大小都一樣，離線測試可以核對
class _RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_int32), ("top", ctypes.c_int32), ("right", ctypes.c_int32), ("bottom", ctypes.c_int32)]


class _MONITORINFOEXW(ctypes.Structure):                 # 104 位元組
    _fields_ = [("cbSize", ctypes.c_uint32), ("rcMonitor", _RECT), ("rcWork", _RECT),
                ("dwFlags", ctypes.c_uint32), ("szDevice", ctypes.c_uint16 * 32)]


class _DEVMODEW(ctypes.Structure):                       # 220 位元組；只用到解析度和更新率
    _fields_ = [("dmDeviceName", ctypes.c_uint16 * 32), ("dmSpecVersion", ctypes.c_uint16),
                ("dmDriverVersion", ctypes.c_uint16), ("dmSize", ctypes.c_uint16), ("dmDriverExtra", ctypes.c_uint16),
                ("dmFields", ctypes.c_uint32), ("dmPositionX", ctypes.c_int32), ("dmPositionY", ctypes.c_int32),
                ("dmDisplayOrientation", ctypes.c_uint32), ("dmDisplayFixedOutput", ctypes.c_uint32),
                ("dmColor", ctypes.c_int16), ("dmDuplex", ctypes.c_int16), ("dmYResolution", ctypes.c_int16),
                ("dmTTOption", ctypes.c_int16), ("dmCollate", ctypes.c_int16), ("dmFormName", ctypes.c_uint16 * 32),
                ("dmLogPixels", ctypes.c_uint16), ("dmBitsPerPel", ctypes.c_uint32), ("dmPelsWidth", ctypes.c_uint32),
                ("dmPelsHeight", ctypes.c_uint32), ("dmDisplayFlags", ctypes.c_uint32),
                ("dmDisplayFrequency", ctypes.c_uint32), ("dmICMMethod", ctypes.c_uint32), ("dmICMIntent", ctypes.c_uint32),
                ("dmMediaType", ctypes.c_uint32), ("dmDitherType", ctypes.c_uint32), ("dmReserved1", ctypes.c_uint32),
                ("dmReserved2", ctypes.c_uint32), ("dmPanningWidth", ctypes.c_uint32), ("dmPanningHeight", ctypes.c_uint32)]


class _LUID(ctypes.Structure):
    _fields_ = [("LowPart", ctypes.c_uint32), ("HighPart", ctypes.c_int32)]


class _DC_PATH(ctypes.Structure):                        # DISPLAYCONFIG_PATH_INFO，72 位元組
    _fields_ = [("srcAdapter", _LUID), ("srcId", ctypes.c_uint32), ("srcModeIdx", ctypes.c_uint32), ("srcFlags", ctypes.c_uint32),
                ("dstAdapter", _LUID), ("dstId", ctypes.c_uint32), ("dstModeIdx", ctypes.c_uint32),
                ("outputTechnology", ctypes.c_uint32), ("rotation", ctypes.c_uint32), ("scaling", ctypes.c_uint32),
                ("refreshNum", ctypes.c_uint32), ("refreshDen", ctypes.c_uint32), ("scanLine", ctypes.c_uint32),
                ("targetAvailable", ctypes.c_int32), ("dstFlags", ctypes.c_uint32), ("flags", ctypes.c_uint32)]


class _DC_HEADER(ctypes.Structure):                      # DISPLAYCONFIG_DEVICE_INFO_HEADER，20 位元組
    _fields_ = [("type", ctypes.c_uint32), ("size", ctypes.c_uint32), ("adapterId", _LUID), ("id", ctypes.c_uint32)]


class _DC_SOURCE_NAME(ctypes.Structure):                 # 84 位元組
    _fields_ = [("header", _DC_HEADER), ("viewGdiDeviceName", ctypes.c_uint16 * 32)]


class _DC_TARGET_NAME(ctypes.Structure):                 # 420 位元組
    _fields_ = [("header", _DC_HEADER), ("flags", ctypes.c_uint32), ("outputTechnology", ctypes.c_uint32),
                ("edidManufactureId", ctypes.c_uint16), ("edidProductCodeId", ctypes.c_uint16),
                ("connectorInstance", ctypes.c_uint32), ("monitorFriendlyDeviceName", ctypes.c_uint16 * 64),
                ("monitorDevicePath", ctypes.c_uint16 * 128)]


def _wstr(buf):
    """Windows 的寬字元陣列轉成字串。"""
    return bytes(buf).decode("utf-16-le", "replace").split("\0")[0]


def _display_names():
    """Windows 的裝置名稱（\\\\.\\DISPLAY1）→（螢幕的型號名稱, 接法）。查不到就回傳空的 dict。"""
    tech = {0: "VGA", 4: "DVI", 5: "HDMI", 6: "LVDS", 10: "DisplayPort", 11: "內建", 0x80000000: "內建"}
    u = ctypes.windll.user32
    n_path, n_mode = ctypes.c_uint32(0), ctypes.c_uint32(0)
    if u.GetDisplayConfigBufferSizes(2, ctypes.byref(n_path), ctypes.byref(n_mode)) != 0:     # 2：只看使用中的
        return {}
    paths = (_DC_PATH * max(n_path.value, 1))()
    modes = (ctypes.c_uint8 * (64 * max(n_mode.value, 1)))()
    if u.QueryDisplayConfig(2, ctypes.byref(n_path), paths, ctypes.byref(n_mode), modes, None) != 0:
        return {}
    names = {}
    for i in range(n_path.value):
        src, dst = _DC_SOURCE_NAME(), _DC_TARGET_NAME()
        src.header.type, src.header.size, src.header.adapterId, src.header.id = 1, ctypes.sizeof(src), paths[i].srcAdapter, paths[i].srcId
        dst.header.type, dst.header.size, dst.header.adapterId, dst.header.id = 2, ctypes.sizeof(dst), paths[i].dstAdapter, paths[i].dstId
        if u.DisplayConfigGetDeviceInfo(ctypes.byref(src)) != 0 or u.DisplayConfigGetDeviceInfo(ctypes.byref(dst)) != 0:
            continue
        names[_wstr(src.viewGdiDeviceName)] = (_wstr(dst.monitorFriendlyDeviceName).strip(), tech.get(dst.outputTechnology, ""))
    return names


def monitor_info(details=True):
    """偵測接著的螢幕，回傳每個螢幕一個 dict，主螢幕排第一。

    rect：在這支程式的座標系裡的 (x, y, w, h)，移動滑鼠用這個。device：Windows 的裝置名稱。
    details=True 時另外查 pixels（Windows 實際輸出的解析度）、hz、name（型號）、link（接法）、inch（面板對角線，
    螢幕自己回報的，不一定準）。每一項都可能查不到，查不到時維持預設值，不影響其他項目。"""
    from ctypes import wintypes
    u = ctypes.windll.user32
    found = []
    PROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC,
                              ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)

    def cb(hmon, _hdc, rc, _lp):
        r = rc.contents
        found.append((hmon, (r.left, r.top, r.right - r.left, r.bottom - r.top)))
        return True

    enum = u.EnumDisplayMonitors
    enum.argtypes = [wintypes.HDC, ctypes.c_void_p, PROC, wintypes.LPARAM]
    enum(None, None, PROC(cb), 0)

    names = {}
    if details:
        try:
            names = _display_names()
        except Exception:
            names = {}
    infos = []
    for hmon, rect in found:
        m = {"rect": rect, "device": "", "primary": rect[:2] == (0, 0), "pixels": (rect[2], rect[3]),
             "hz": 0, "name": "", "link": "", "inch": None}
        try:
            mi = _MONITORINFOEXW()
            mi.cbSize = ctypes.sizeof(mi)
            u.GetMonitorInfoW.argtypes = [ctypes.c_void_p, ctypes.POINTER(_MONITORINFOEXW)]
            if u.GetMonitorInfoW(hmon, ctypes.byref(mi)):
                m["device"], m["primary"] = _wstr(mi.szDevice), bool(mi.dwFlags & 1)
        except Exception:
            pass
        if details and m["device"]:
            try:
                dm = _DEVMODEW()
                dm.dmSize = ctypes.sizeof(dm)
                u.EnumDisplaySettingsW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.POINTER(_DEVMODEW)]
                if u.EnumDisplaySettingsW(m["device"], 0xFFFFFFFF, ctypes.byref(dm)) and dm.dmPelsWidth:   # 目前的顯示模式
                    m["pixels"], m["hz"] = (int(dm.dmPelsWidth), int(dm.dmPelsHeight)), int(dm.dmDisplayFrequency)
            except Exception:
                pass
            try:
                g = ctypes.windll.gdi32
                g.CreateDCW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_void_p]
                g.CreateDCW.restype = ctypes.c_void_p
                g.GetDeviceCaps.argtypes = [ctypes.c_void_p, ctypes.c_int]
                g.DeleteDC.argtypes = [ctypes.c_void_p]
                hdc = g.CreateDCW(m["device"], m["device"], None, None)
                if hdc:
                    mm_w, mm_h = g.GetDeviceCaps(hdc, 4), g.GetDeviceCaps(hdc, 6)     # 面板的寬、高（公釐）
                    g.DeleteDC(hdc)
                    inch = math.hypot(mm_w, mm_h) / 25.4
                    if 5 <= inch <= 200:
                        m["inch"] = inch
            except Exception:
                pass
            m["name"], m["link"] = names.get(m["device"], ("", ""))
        infos.append(m)
    return sorted(infos, key=lambda m: (not m["primary"], m["rect"][0], m["rect"][1]))


def list_monitors():
    """回傳 [(x, y, w, h), ...]，主螢幕排第一。"""
    return [m["rect"] for m in monitor_info(details=False)]


def as_monitor(m):
    """接受 monitor_info() 的 dict，或只有 (x, y, w, h) 的舊格式，一律變成 dict。"""
    if isinstance(m, dict):
        return m
    rect = tuple(m)
    return {"rect": rect, "device": "", "primary": rect[:2] == (0, 0), "pixels": (rect[2], rect[3]),
            "hz": 0, "name": "", "link": "", "inch": None}


def monitor_label(m):
    """給人看的一行描述：型號、實際解析度、更新率、吋數、是不是主螢幕、有沒有被 Windows 縮放。"""
    m = as_monitor(m)
    (pw, ph), (_, _, w, h) = m["pixels"], m["rect"]
    parts = [m["name"] or "螢幕", f"{pw}×{ph}"]
    if m["hz"] > 1:
        parts.append(f"{m['hz']} Hz")
    if m["inch"]:
        parts.append(f"約 {m['inch']:.0f} 吋")
    if m["link"]:
        parts.append(m["link"])
    notes = []
    if m["primary"]:
        notes.append("主螢幕")
    if w and abs(pw / w - 1) > 0.02:
        notes.append(f"程式看到的是 {w}×{h}，Windows 縮放 {pw / w * 100:.0f}%")
    return "　".join(parts) + (f"（{'，'.join(notes)}）" if notes else "")


def pick_monitor(setting, monitors):
    """依設定挑出要用的螢幕，回傳它在清單裡的位置。

    "auto"：挑面板最大的（通常就是電視）；吋數查不到時比解析度，再相同就用主螢幕。數字：直接當編號，超出範圍就用最後一個。"""
    monitors = [as_monitor(m) for m in monitors]
    if not monitors:
        raise SystemExit("找不到任何螢幕。")
    if str(setting).strip().lower() == "auto":
        return max(range(len(monitors)), key=lambda i: (monitors[i]["inch"] or 0.0,
                                                        monitors[i]["pixels"][0] * monitors[i]["pixels"][1],
                                                        monitors[i]["primary"], -i))
    try:
        return min(max(int(setting), 0), len(monitors) - 1)
    except (TypeError, ValueError):
        return pick_monitor("auto", monitors)


def same_screen(cal, rect, device):
    """校正檔是不是替這個螢幕量的。

    新的校正檔記了螢幕的裝置名稱，用名稱比：同一個螢幕只是換了解析度，校正仍然有效（校正量的是螢幕在房間裡的位置）。
    舊的校正檔只記了位置和解析度：左上角位置相同、長寬比也相同，就當成同一個螢幕（只是解析度或縮放的算法不同）。"""
    if cal.get("monitor_id") and device:
        return cal["monitor_id"] == device
    old = tuple(cal.get("monitor", ()))
    if len(old) != 4 or old[3] <= 0 or rect[3] <= 0:
        return False
    return tuple(old[:2]) == tuple(rect[:2]) and abs(old[2] / old[3] - rect[2] / rect[3]) < 0.01


class Output:
    """用 SendInput 送出絕對座標滑鼠與鍵盤掃描碼。"""
    MOUSE = {"left": (0x0002, 0x0004), "right": (0x0008, 0x0010), "middle": (0x0020, 0x0040)}

    def __init__(self, rect, device=""):
        from ctypes import wintypes

        class MOUSEINPUT(ctypes.Structure):
            _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                        ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("extra", ctypes.c_void_p)]

        class KEYBDINPUT(ctypes.Structure):
            _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                        ("time", wintypes.DWORD), ("extra", ctypes.c_void_p)]

        class U(ctypes.Union):
            _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT)]

        class INPUT(ctypes.Structure):
            _anonymous_ = ("u",)
            _fields_ = [("type", wintypes.DWORD), ("u", U)]

        self.INPUT, self.MI, self.KI = INPUT, MOUSEINPUT, KEYBDINPUT
        self.user32 = ctypes.windll.user32
        self.rect, self.device = tuple(rect), device
        self.virt = self._virtual_desktop()

    def _virtual_desktop(self):
        gm = self.user32.GetSystemMetrics
        return (gm(76), gm(77), gm(78), gm(79))          # 虛擬桌面 x, y, w, h

    def refresh(self):
        """螢幕的解析度或排列改變時（例如遊戲用自己的解析度進全螢幕），更新目標螢幕的位置和大小。有變動時回傳 True。"""
        if not self.device:
            return False
        try:
            rect = next((tuple(m["rect"]) for m in monitor_info(details=False) if m["device"] == self.device), None)
            virt = self._virtual_desktop()
        except Exception:
            return False
        if rect is None or rect[2] <= 0 or rect[3] <= 0:      # 切換的瞬間可能查不到，沿用原本的
            return False
        changed = rect != self.rect or virt != self.virt
        self.rect, self.virt = rect, virt
        return changed

    def _send(self, inp):
        self.user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(inp))

    def _mouse(self, flags, dx=0, dy=0):
        self._send(self.INPUT(type=0, mi=self.MI(dx, dy, 0, flags, 0, None)))

    def move(self, s, t):
        x, y, w, h = self.rect
        vx, vy, vw, vh = self.virt
        ax = round((x + s * (w - 1) - vx) * 65535 / max(vw - 1, 1))
        ay = round((y + t * (h - 1) - vy) * 65535 / max(vh - 1, 1))
        self._mouse(0x0001 | 0x8000 | 0x4000, ax, ay)    # MOVE | ABSOLUTE | VIRTUALDESK

    def press(self, action, down):
        if action in self.MOUSE:
            self._mouse(self.MOUSE[action][0 if down else 1])
        elif action.startswith("key:"):
            flags = 0x0008 | (0 if down else 0x0002)     # SCANCODE | KEYUP
            self._send(self.INPUT(type=1, ki=self.KI(0, SCANCODES[action[4:]], flags, 0, None)))

    def key_down(self, vk):
        return bool(self.user32.GetAsyncKeyState(vk) & 0x8000)

    def foreground(self):
        """前景視窗的（標題, 類別名稱, (x, y, w, h)）；沒有前景視窗時回傳 None。"""
        from ctypes import wintypes
        u = self.user32
        u.GetForegroundWindow.restype = wintypes.HWND
        u.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        u.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        u.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        hwnd = u.GetForegroundWindow()
        if not hwnd:
            return None
        name, title = ctypes.create_unicode_buffer(128), ctypes.create_unicode_buffer(200)
        u.GetClassNameW(hwnd, name, 128)
        u.GetWindowTextW(hwnd, title, 200)
        r = wintypes.RECT()
        if not u.GetWindowRect(hwnd, ctypes.byref(r)):
            return None
        return title.value, name.value, (r.left, r.top, r.right - r.left, r.bottom - r.top)

    def fullscreen_app(self):
        """前景視窗是否鋪滿目標螢幕（全螢幕或無邊框視窗的遊戲）。桌面、工作列、開始功能表不算。"""
        fg = self.foreground()
        if fg is None:
            return False
        _, name, (left, top, width, height) = fg
        if name in ("Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd",
                    "Windows.UI.Core.CoreWindow", "XamlExplorerHostIslandWindow", "TopLevelWindowForOverflowXamlIsland"):
            return False
        x, y, w, h = self.rect
        return left <= x and top <= y and left + width >= x + w and top + height >= y + h


# ───────────────────────── 校正流程 ─────────────────────────
class CalibUI:
    """鋪滿電視的全黑視窗，顯示指示文字與目標十字。"""

    def __init__(self, rect):
        import tkinter as tk
        x, y, self.w, self.h = rect
        self.root = tk.Tk()
        self.root.overrideredirect(True)
        self.root.geometry(f"{self.w}x{self.h}+{x}+{y}")
        self.root.attributes("-topmost", True)
        self.cv = tk.Canvas(self.root, bg="black", highlightthickness=0)
        self.cv.pack(fill="both", expand=True)
        self.cancelled = False
        self.root.bind("<Escape>", lambda e: setattr(self, "cancelled", True))
        self.root.focus_force()

    def show(self, text, target=None, color="#00ff66"):
        self.cv.delete("all")
        ty = self.h * (0.5 if target is None or abs(target[1] - 0.5) > 0.15 else 0.2)
        self.cv.create_text(self.w / 2, ty, text=text, fill="white", justify="center",
                            font=("Microsoft JhengHei", max(self.h // 32, 14)))
        if target is not None:
            cx, cy, r = target[0] * (self.w - 1), target[1] * (self.h - 1), self.h // 14
            self.cv.create_line(cx - r, cy, cx + r, cy, fill=color, width=4)
            self.cv.create_line(cx, cy - r, cx, cy + r, fill=color, width=4)
            self.cv.create_oval(cx - r / 2, cy - r / 2, cx + r / 2, cy + r / 2, outline=color, width=4)
        self._status = None
        self.pump()

    def status(self, text):
        """在畫面底部顯示（或清掉）一行紅色的狀態訊息。"""
        if text == getattr(self, "_status", None):
            return
        self._status = text
        self.cv.delete("status")
        if text:
            self.cv.create_text(self.w / 2, self.h * 0.9, text=text, fill="#ff5555", justify="center",
                                font=("Microsoft JhengHei", max(self.h // 36, 13)), tags="status")

    def pump(self):
        self.root.update()

    def close(self):
        self.root.destroy()


def wait_trigger(vr, ui):
    """等待一次扣扳機，回傳扣下前約 80ms 的 (R, p)，避開扣扳機造成的晃動。"""
    hist = collections.deque(maxlen=120)
    released_since = None                    # 必須先放開扳機至少 0.25 秒才開始等
    bad_since = None
    while True:
        ui.pump()
        if ui.cancelled:
            ui.close()
            sys.exit("已取消校正。")
        now = time.perf_counter()
        s = vr.read()
        if s is None:                        # 追蹤不可靠：超過 0.7 秒就把原因顯示在畫面上
            bad_since = bad_since or now
            if now - bad_since > 0.7:
                ui.status("現在不能取樣：" + (getattr(vr, "problem", None) or "收不到追蹤資料"))
            released_since = None
            hist.clear()
        else:
            if bad_since is not None:
                bad_since = None
                ui.status("")
            R, p, btn = s
            if not btn["trigger"]:
                if released_since is None:
                    released_since = now
                hist.append((now, R, p, getattr(vr, "hmd_speed", (0.0, 0.0))))
            else:
                if released_since is not None and now - released_since >= 0.25 and hist:
                    _, R0, p0, (lin, ang) = min(hist, key=lambda h: abs(h[0] - (now - 0.08)))
                    if lin <= 0.05 and ang <= 0.3:
                        ui.status("")
                        return R0, p0
                    ui.status("這一發不算：頭顯正在移動。頭顯要放在固定的地方，不能戴著或拿著。")
                released_since = None
                hist.clear()
        time.sleep(0.004)


def _dump(vr, R, p):
    d = {"R": np.asarray(R).tolist(), "p": np.asarray(p).tolist(), "time": time.time()}
    try:
        d.update(vr.snapshot())
    except Exception as e:
        d["snapshot_error"] = repr(e)
    return d


def describe_position(o, u, v, p):
    """把手把位置換成相對螢幕的白話描述，方便和實際坐的位置對照。"""
    d = p - (o + 0.5 * u + 0.5 * v)
    front, side, up = -(d @ unit(np.cross(u, v))), d @ unit(u), -(d @ unit(v))
    text = (f"離螢幕平面 {front * 100:.0f} cm、在螢幕中心{'右' if side > 0 else '左'}邊 {abs(side) * 100:.0f} cm、"
            f"比螢幕中心{'高' if up > 0 else '低'} {abs(up) * 100:.0f} cm")
    return text + ("（算出來在螢幕背面，不合理）" if front < 0 else "")


def calibrate(vr, rect):
    debug = {"rect": list(rect), "tv_inch": TV_DIAGONAL_INCH, "corners": [], "rounds": []}
    debug_file = CALIB_FILE.with_name("questgun_debug.json")
    ui = CalibUI(rect)
    anchor = getattr(vr, "anchor", "room")
    debug["anchor"] = anchor
    if anchor in ("hmd", "link"):
        ui.show("開始前：頭顯要放在固定的地方\n\n"
                "把頭顯放在桌上或架子上，鏡頭朝向房間、不要被擋住。\n"
                "它必須保持喚醒，而且從現在到玩完都不要碰它。\n\n"
                "放好之後，拿著手把扣一下扳機開始\n\n（Esc 取消）")
        wait_trigger(vr, ui)
    corners = [("左上角", (0, 0)), ("右上角", (1, 0)), ("右下角", (1, 1)), ("左下角", (0, 1))]
    note = ""
    while True:
        pts = []
        for name, pos in corners:
            ui.show(f"{note}步驟 1／2：量螢幕位置\n\n把手把前端貼在螢幕【{name}】的畫面邊緣\n然後扣一下扳機\n\n（Esc 取消）",
                    pos, "#ffcc00")
            R, p = wait_trigger(vr, ui)
            pts.append(p)
            debug["corners"].append({"name": name, **_dump(vr, R, p)})
        o, u, v, resid = fit_screen(*pts)
        width_m, height_m = np.linalg.norm(u), np.linalg.norm(v)
        aspect_err = abs((width_m / height_m) / (rect[2] / rect[3]) - 1)
        size_note, size_ok = "", True
        if TV_DIAGONAL_INCH:                  # 有給電視尺寸就順便核對量到的大小
            ratio = rect[2] / rect[3]
            exp_w = TV_DIAGONAL_INCH * 0.0254 * ratio / math.hypot(ratio, 1)
            size_ok = abs(width_m / exp_w - 1) < 0.08 and abs(height_m / (exp_w / ratio) - 1) < 0.08
            size_note = f"\n{TV_DIAGONAL_INCH:g} 吋電視的畫面應該是 {exp_w * 100:.0f} × {exp_w / ratio * 100:.0f} cm。"
        if resid < 0.03 and aspect_err < 0.15 and width_m > 0.3 and size_ok:
            break
        note = (f"量到的螢幕不對（寬 {width_m * 100:.0f} × 高 {height_m * 100:.0f} cm、"
                f"誤差 {resid * 100:.1f} cm、長寬比偏差 {aspect_err * 100:.0f}%），請重量一次。{size_note}\n"
                f"要走到電視前，讓手把真的碰到畫面的四個角。\n\n")
    print(f"螢幕量到 {width_m * 100:.0f} × {height_m * 100:.0f} cm（角點誤差 {resid * 100:.1f} cm，"
          f"長寬比偏差 {aspect_err * 100:.0f}%）")

    targets = AIM_TARGETS
    total = len(targets) * AIM_PASSES
    note = ""
    while True:
        samples, shots = [], []
        for rnd in range(AIM_PASSES):
            for i, tgt in enumerate(targets, 1):
                warn = ""
                while True:
                    ui.show(f"{note}{warn}步驟 2／2：校正瞄準\n\n到平常玩的位置（沙發上），用玩遊戲時的握法和姿勢\n"
                            f"瞄準十字再扣扳機（{rnd * len(targets) + i}／{total}）", tgt)
                    R, p = wait_trigger(vr, ui)
                    dist = float(np.linalg.norm(o + tgt[0] * u + tgt[1] * v - p))
                    if dist >= MIN_AIM_DISTANCE:
                        break
                    warn = (f"太近了：手把離十字只有 {dist * 100:.0f} cm。\n"
                            f"這一步不是用碰的，請退到至少 {MIN_AIM_DISTANCE * 100:.0f} cm 外再瞄準。\n\n")
                note = ""
                samples.append((R, p, tgt))
                shots.append({"target": list(tgt), **_dump(vr, R, p)})
        aim, depth, spread = solve_aim(samples, o, u, v)
        o2 = shift_plane(o, u, v, depth)[0]
        print("各發：" + "、".join(
            f"距離 {np.linalg.norm(o2 + s * u + t * v - p) * 100:.0f} cm 偏 "
            f"{math.degrees(math.acos(float(np.clip((R.T @ unit(o2 + s * u + t * v - p)) @ aim, -1, 1)))):.1f}°"
            for R, p, (s, t) in samples))
        if spread > MAX_AIM_SPREAD:           # 把幾種可能的錯誤各試一次，看哪一種能讓各發對得起來
            alt = {"旋轉轉置": [(R.T, p, t) for R, p, t in samples],
                   "左右鏡射": [(R, p, (1 - s, t)) for R, p, (s, t) in samples],
                   "上下鏡射": [(R, p, (s, 1 - t)) for R, p, (s, t) in samples],
                   "上下左右鏡射": [(R, p, (1 - s, 1 - t)) for R, p, (s, t) in samples]}
            print(f"診斷：原本 {spread:.1f}°、" + "、".join(f"{k} {solve_aim(sm, o, u, v)[2]:.1f}°" for k, sm in alt.items()))
        print("程式算出你的位置：" + describe_position(o, u, v, samples[0][1]))
        gain, err_before, err_after = fit_gain(samples, o2, u, v, aim)
        if not HABIT_CORRECTION:
            gain, err_after = [1.0, 0.0, 1.0, 0.0], err_before
            if err_before is not None:
                print(f"瞄準習慣修正：關閉；平均落點誤差 {err_before * 100:.1f} cm")
        elif err_before is not None and gain != [1.0, 0.0, 1.0, 0.0]:
            print(f"瞄準習慣修正：左右 ×{gain[0]:.2f}、上下 ×{gain[2]:.2f}；"
                  f"平均落點誤差 {err_before * 100:.1f} cm → {err_after * 100:.1f} cm")
        elif err_before is not None:
            print(f"瞄準習慣修正：不採用（各發不夠一致）；平均落點誤差 {err_before * 100:.1f} cm")
        debug["rounds"].append({"spread": spread, "depth": depth, "aim": aim.tolist(), "gain": gain, "shots": shots})
        debug.update(o=o.tolist(), u=u.tolist(), v=v.tolist())
        try:
            debug_file.write_text(json.dumps(debug), encoding="utf-8")
        except Exception as e:
            print(f"除錯資料寫入失敗：{e}")
        if spread <= MAX_AIM_SPREAD:
            break
        if len(debug["rounds"]) >= 2:         # 連續兩輪都不一致就不是手抖的問題，停下來查原因
            ui.show(f"兩輪的方向都對不起來（{spread:.1f}°），先停在這裡。\n資料已經存下來，不用再重做。")
            t_end = time.perf_counter() + 4
            while time.perf_counter() < t_end:
                ui.pump()
                time.sleep(0.02)
            ui.close()
            sys.exit(f"校正沒有完成。除錯資料已存到 {debug_file.name}。")
        note = (f"各發反推出的槍口方向彼此差太多（{spread:.1f}°），這次不採用，請再做一輪。\n"
                f"每一發都要握穩、真的對準十字之後再扣扳機。（Esc 取消）\n\n")
    ui.show(f"校正完成\n\n螢幕 {width_m * 100:.0f} × {height_m * 100:.0f} cm　角點誤差 {resid * 100:.1f} cm\n"
            f"瞄準一致性 {spread:.1f}°"
            + (f"　平均落點誤差 {err_after * 100:.1f} cm" if err_after is not None else ""))
    t_end = time.perf_counter() + 3
    while time.perf_counter() < t_end:
        ui.pump()
        time.sleep(0.02)
    ui.close()
    cal = {"o": o.tolist(), "u": u.tolist(), "v": v.tolist(), "aim": aim.tolist(),
           "depth": depth, "gain": gain, "monitor": list(rect), "monitor_id": TARGET_DEVICE, "anchor": anchor}
    CALIB_FILE.write_text(json.dumps(cal, indent=2), encoding="utf-8")
    print(f"校正已存到 {CALIB_FILE.name}（瞄準一致性 {spread:.1f}°）")
    return cal


# ───────────────────────── 雙人模式（2P） ─────────────────────────
def calibrate_keep_p2(vr, rect, previous):
    """重做 1P 的校正，並把先前的 2P 校正留下來（2P 的槍口方向是相對手把本身的，不必跟著重做）。"""
    cal = calibrate(vr, rect)
    if previous and previous.get("p2"):
        cal["p2"] = previous["p2"]
        CALIB_FILE.write_text(json.dumps(cal, indent=2), encoding="utf-8")
    return cal


def calibrate_p2(vr, rect, cal):
    """2P 的槍口方向校正。螢幕位置沿用 1P 量到的結果，所以只做「瞄準十字」這一步。"""
    o, u, v = (np.array(cal[k]) for k in ("o", "u", "v"))
    hand_name = "左手" if getattr(vr, "hand", "left") == "left" else "右手"
    total = len(AIM_TARGETS) * AIM_PASSES
    ui = CalibUI(rect)
    note, rounds = "", 0
    while True:
        samples = []
        for rnd in range(AIM_PASSES):
            for i, tgt in enumerate(AIM_TARGETS, 1):
                warn = ""
                while True:
                    ui.show(f"{note}{warn}2P 瞄準校正（{hand_name}的手把）\n\n請 2P 到平常玩的位置，用玩遊戲時的握法和姿勢\n"
                            f"瞄準十字再扣扳機（{rnd * len(AIM_TARGETS) + i}／{total}）\n\n（Esc 取消）", tgt, "#66ccff")
                    R, p = wait_trigger(vr, ui)
                    dist = float(np.linalg.norm(o + tgt[0] * u + tgt[1] * v - p))
                    if dist >= MIN_AIM_DISTANCE:
                        break
                    warn = (f"太近了：手把離十字只有 {dist * 100:.0f} cm。\n"
                            f"請退到至少 {MIN_AIM_DISTANCE * 100:.0f} cm 外再瞄準。\n\n")
                note = ""
                samples.append((R, p, tgt))
        aim, depth, spread = solve_aim(samples, o, u, v)
        rounds += 1
        print(f"2P 校正第 {rounds} 輪：瞄準一致性 {spread:.1f}°")
        if spread <= MAX_AIM_SPREAD:
            break
        if rounds >= 2:                       # 和 1P 一樣，連續兩輪對不起來就停下來
            ui.show(f"2P 兩輪的方向都對不起來（{spread:.1f}°），先停在這裡。")
            t_end = time.perf_counter() + 4
            while time.perf_counter() < t_end:
                ui.pump()
                time.sleep(0.02)
            ui.close()
            sys.exit("2P 校正沒有完成。1P 的校正不受影響。")
        note = (f"各發反推出的槍口方向彼此差太多（{spread:.1f}°），這次不採用，請再做一輪。\n"
                f"每一發都要握穩、真的對準十字之後再扣扳機。\n\n")
    ui.show(f"2P 校正完成\n\n瞄準一致性 {spread:.1f}°")
    t_end = time.perf_counter() + 3
    while time.perf_counter() < t_end:
        ui.pump()
        time.sleep(0.02)
    ui.close()
    cal["p2"] = {"aim": aim.tolist(), "depth": depth, "hand": getattr(vr, "hand", "left")}
    CALIB_FILE.write_text(json.dumps(cal, indent=2), encoding="utf-8")
    print(f"2P 校正已存到 {CALIB_FILE.name}（瞄準一致性 {spread:.1f}°）")
    return cal


class SharedAim:
    """把 2P 的瞄準點放進具名共享記憶體，遊戲外掛每一幀來讀。

    內容（小端序，共 32 位元組）：識別碼 "QGP2"、版本、計數器（每寫一次加一，外掛靠它判斷程式還活著）、
    旗標（bit0＝槍口指向螢幕平面，bit1＝落在畫面內）、x、y（0~1，原點在畫面左上角）、保留兩欄。"""
    FMT = "<IIIIffII"
    MAGIC = 0x32504751

    def __init__(self, name=P2_SHARE_NAME):
        import mmap
        size = struct.calcsize(self.FMT)
        self.mm = mmap.mmap(-1, size, tagname=name) if sys.platform == "win32" else mmap.mmap(-1, size)
        self.counter = 0
        self.write(None, False)

    def write(self, pos, on_screen):
        self.counter = (self.counter + 1) & 0xFFFFFFFF
        x, y = (float(pos[0]), float(pos[1])) if pos is not None else (0.5, 0.5)
        flags = (1 if pos is not None else 0) | (2 if on_screen else 0)
        struct.pack_into(self.FMT, self.mm, 0, self.MAGIC, 1, self.counter, flags, x, y, 0, 0)

    def close(self):
        try:
            self.mm.close()
        except Exception:
            pass


class VirtualPad:
    """虛擬 Xbox 360 手把（vgamepad 套件 + ViGEmBus 驅動）。沒有安裝時 ok 為 False，其他方法都不做事。"""
    BUTTONS = {"A": "A", "B": "B", "X": "X", "Y": "Y", "START": "START", "BACK": "BACK", "LB": "LEFT_SHOULDER",
               "RB": "RIGHT_SHOULDER", "L3": "LEFT_THUMB", "R3": "RIGHT_THUMB", "UP": "DPAD_UP", "DOWN": "DPAD_DOWN",
               "LEFT": "DPAD_LEFT", "RIGHT": "DPAD_RIGHT"}

    def __init__(self):
        self.ok, self.error, self.dirty = False, "", False
        try:
            import vgamepad
            self.vg = vgamepad
            self.pad = vgamepad.VX360Gamepad()
            self.ok = True
        except ImportError:
            self.error = "還沒安裝 vgamepad"
        except Exception as e:                # 套件有裝但驅動（ViGEmBus）連不上
            self.error = f"虛擬手把驅動沒有回應（{e}）"

    def set(self, name, down):
        if not self.ok:
            return
        if name == "RT":
            self.pad.right_trigger(value=255 if down else 0)
        elif name == "LT":
            self.pad.left_trigger(value=255 if down else 0)
        else:
            button = getattr(self.vg.XUSB_BUTTON, "XUSB_GAMEPAD_" + self.BUTTONS[name])
            (self.pad.press_button if down else self.pad.release_button)(button=button)
        self.dirty = True

    def stick(self, x, y):
        if self.ok:
            self.pad.left_joystick_float(x_value_float=float(np.clip(x, -1, 1)), y_value_float=float(np.clip(y, -1, 1)))
            self.dirty = True

    def flush(self):
        if self.ok and self.dirty:
            self.pad.update()
            self.dirty = False

    def close(self):
        if self.ok:
            try:
                self.pad.reset()
                self.pad.update()
            except Exception:
                pass
            self.ok = False
            self.pad = None                   # 放掉物件，虛擬手把就會從系統裡拔除


def valid_p2_bindings(bindings):
    """只留下認得的按鍵名稱，其餘的印出提醒。"""
    names = set(VirtualPad.BUTTONS) | {"RT", "LT"}
    good = {}
    for key, target in dict(bindings or {}).items():
        target = str(target).upper()
        if key in ("trigger", "grip", "a", "b", "stick") and target in names:
            good[key] = target
        elif target not in ("", "NONE"):
            print(f"2P 按鍵設定「{key} → {target}」看不懂，已略過。可用的名稱：{'、'.join(sorted(names))}")
    return good


class Player2:
    """2P：讀另一支手把，把瞄準點交給遊戲外掛，按鍵送到虛擬手把。和 1P 的滑鼠輸出互不干擾。"""

    def __init__(self, vr, cal, share=None, pad=None):
        self.vr = vr
        self.share = share or SharedAim()
        self.pad = pad or VirtualPad()
        self.filt = OneEuro(SMOOTH_MIN_CUTOFF, SMOOTH_BETA)
        self.held, self.active, self.problem = {}, collections.Counter(), None
        self.load(cal)
        if self.pad.ok:
            print("2P：已建立虛擬 Xbox 手把。" + "　".join(f"{k}→{t}" for k, t in P2_BINDINGS.items()))
        else:
            print(f"2P：{self.pad.error}，所以 2P 的按鍵送不出去（準心仍會動）。\n"
                  f"　　安裝方法：在終端機執行　py -3.11 -m pip install vgamepad　（過程中會跳出 ViGEmBus 驅動的安裝精靈）")

    def load(self, cal):
        c = cal["p2"]
        self.o, self.u, self.v = shift_plane(np.array(cal["o"]), np.array(cal["u"]), np.array(cal["v"]), c["depth"])
        self.aim = np.array(c["aim"])

    def _press(self, target, down):
        self.active[target] += 1 if down else -1
        if self.active[target] == (1 if down else 0):     # 兩顆鍵對應同一個輸出時，最後一顆放開才真的放開
            self.pad.set(target, down)

    def release_all(self):
        for name in list(self.held):
            self._press(self.held.pop(name), False)

    def step(self, t0, paused=False):
        s = None if paused else self.vr.read()
        if s is None:
            self.release_all()
            self.share.write(None, False)                 # 計數器照常前進：外掛知道程式還在，只是現在沒有瞄準點
            problem = None if paused else self.vr.problem
            if problem != self.problem and problem:
                print("2P 暫停輸出：" + problem)
            self.problem = problem
            self.pad.flush()
            return
        if self.problem:
            print("2P 追蹤恢復")
            self.problem = None
        R, p, btn = s
        hit = intersect(self.o, self.u, self.v, p, R @ self.aim)
        if hit is not None:
            hit = 0.5 + (np.asarray(hit) - 0.5) * [SENS_X, SENS_Y]
        on_screen = hit is not None and 0 <= hit[0] <= 1 and 0 <= hit[1] <= 1
        pos = self.filt(np.clip(hit, 0, 1), t0) if hit is not None else None
        self.share.write(pos, on_screen)
        for name, target in P2_BINDINGS.items():
            down = bool(btn.get(name))
            if down and name not in self.held:
                if name == "trigger" and not on_screen and OFFSCREEN_RELOAD and P2_BINDINGS.get("grip"):
                    target = P2_BINDINGS["grip"]          # 和 1P 一樣：有開「畫面外扣扳機」時改送換彈
                self.held[name] = target
                self._press(target, True)
            elif not down and name in self.held:
                self._press(self.held.pop(name), False)
        if P2_STICK_AIM and pos is not None:
            self.pad.stick(pos[0] * 2 - 1, 1 - pos[1] * 2)
        self.pad.flush()

    def close(self):
        self.release_all()
        self.pad.flush()
        self.pad.close()
        self.share.close()


# ───────────────────────── 主迴圈 ─────────────────────────
def run(vr, out, cal, rect, vr2=None):
    def load(c):
        o, u, v = shift_plane(np.array(c["o"]), np.array(c["u"]), np.array(c["v"]), c["depth"])
        return o, u, v, np.array(c["aim"]), c.get("gain", [1.0, 0.0, 1.0, 0.0])

    o, u, v, aim, gain = load(cal)
    p2 = Player2(vr2, cal) if vr2 is not None and cal.get("p2") else None
    filt = OneEuro(SMOOTH_MIN_CUTOFF, SMOOTH_BETA)
    trail = collections.deque(maxlen=120)       # 最近的游標位置，供點擊穩定回頭取樣
    freeze, last_click = None, None             # (開始時間, 固定的位置)
    stabilize, stabilize_checked, rect_checked = CLICK_STABILIZE, 0.0, time.perf_counter()
    screen_px = np.array([rect[2], rect[3]], float)
    held = {}                                   # 手把按鍵 → 目前按住的輸出
    last_problem = None
    adjust_mode, stick_since, hold_used, last_nudge, tap_until, buzz_until = False, None, False, 0.0, None, 0.0
    t_prev = time.perf_counter()

    def signal(entering):
        """進出調整模式的提示：電腦發出嗶聲（進入一聲高音，退出兩聲低音），手把同時震動。"""
        try:
            import threading
            import winsound
            notes = [(1200, 150)] if entering else [(900, 100), (600, 160)]
            threading.Thread(target=lambda: [winsound.Beep(f, d) for f, d in notes], daemon=True).start()
        except Exception:
            pass

    def save_adjust(reason):
        cal["aim"] = aim.tolist()
        CALIB_FILE.write_text(json.dumps(cal, indent=2), encoding="utf-8")
        moved = math.degrees(math.acos(float(np.clip(aim @ aim0, -1, 1))))
        log_event(f"準心調整模式：{reason}，已儲存（和校正結果相差 {moved:.1f}°）")
    aim0 = aim.copy()
    paused, prev_keys = False, {0x77: False, 0x78: False, 0x79: False}
    if not HABIT_CORRECTION:
        gain = [1.0, 0.0, 1.0, 0.0]             # 關閉時，即使校正檔裡存有修正值也不套用
    print("執行中：F8 暫停／恢復　F9 重新校正　F10 結束　｜　按住搖桿 3 秒：進出準心調整模式")

    active = collections.Counter()              # 輸出 → 目前有幾顆手把按鍵按著它（兩顆鍵可以對應同一個輸出）

    def hold(name, action):
        held[name] = action
        active[action] += 1
        if active[action] == 1:
            out.press(action, True)

    def release(name):
        action = held.pop(name)
        active[action] -= 1
        if active[action] == 0:                 # 最後一顆放開時才真的放開
            out.press(action, False)

    def release_all():
        for name in list(held):
            release(name)

    try:
        while True:
            t0 = time.perf_counter()
            edge = {}
            for vk in prev_keys:
                d = out.key_down(vk)
                edge[vk], prev_keys[vk] = d and not prev_keys[vk], d
            if edge[0x79]:
                break
            if edge[0x77]:
                paused = not paused
                print("已暫停" if paused else "已恢復")
            if edge[0x78]:
                release_all()
                if p2 is not None:
                    p2.release_all()
                    p2.pad.flush()
                cal = calibrate_keep_p2(vr, rect, cal)
                o, u, v, aim, gain = load(cal)
                if p2 is not None:
                    p2.load(cal)
                if not HABIT_CORRECTION:
                    gain = [1.0, 0.0, 1.0, 0.0]
                aim0 = aim.copy()

            if t0 - rect_checked > 1.0:             # 每秒看一次螢幕有沒有換解析度或換位置
                rect_checked = t0
                refresh = getattr(out, "refresh", None)
                if refresh is not None and refresh():
                    log_event(f"螢幕的解析度或位置改變：{rect[2]}×{rect[3]} → {out.rect[2]}×{out.rect[3]}，已跟著更新，不用重新校正")
                    rect = tuple(out.rect)
                    screen_px = np.array([rect[2], rect[3]], float)

            if p2 is not None:
                p2.step(t0, paused)
            s = None if paused else vr.read()
            if s is None:
                release_all()
                problem = None if paused else vr.problem
                if problem != last_problem and problem:
                    log_event("暫停輸出：" + problem)
                last_problem = problem
                time.sleep(0.02)
                continue
            if last_problem:
                log_event("追蹤恢復")
                last_problem = None
            R, p, btn = s
            dt, t_prev = min(t0 - t_prev, 0.05), t0

            # 搖桿鍵：短按 = 送出綁定的按鍵；按住 ADJUST_HOLD_SEC 秒 = 進入或退出準心調整模式
            stick, (sx, sy) = btn["stick"], btn.get("axis", (0.0, 0.0))
            if stick:
                if stick_since is None:
                    stick_since, hold_used = t0, False
                elif not hold_used and t0 - stick_since >= ADJUST_HOLD_SEC:
                    hold_used, adjust_mode = True, not adjust_mode
                    last_nudge, buzz_until = t0, t0 + (0.25 if adjust_mode else 0.5)
                    signal(adjust_mode)
                    if adjust_mode:
                        log_event("準心調整模式：開始。推搖桿移動準心，再按住搖桿 3 秒存檔並退出。")
                    else:
                        save_adjust("結束")
            elif stick_since is not None:
                if not hold_used and not adjust_mode and BINDINGS.get("stick"):
                    out.press(BINDINGS["stick"], True)      # 短按：放開時送出一下
                    tap_until = t0 + 0.08
                stick_since = None
            if tap_until is not None and t0 >= tap_until:
                out.press(BINDINGS["stick"], False)
                tap_until = None
            if adjust_mode:
                if not stick and (abs(sx) > 0.3 or abs(sy) > 0.3):      # 按著搖桿時不移動，免得進出時推歪
                    step = math.radians(AIM_ADJUST_DEG_PER_SEC) * dt
                    aim = nudge_aim(aim, sx * step, sy * step)
                    last_nudge = t0
                elif t0 - last_nudge > ADJUST_IDLE_EXIT_SEC:
                    adjust_mode, buzz_until = False, t0 + 0.5
                    signal(False)
                    save_adjust(f"{ADJUST_IDLE_EXIT_SEC:.0f} 秒沒有操作，自動結束")
            if t0 < buzz_until and hasattr(vr, "haptic"):
                vr.haptic()

            hit = intersect(o, u, v, p, R @ aim)
            if hit is not None:
                hit = 0.5 + (apply_gain(gain, hit) - 0.5) * [SENS_X, SENS_Y]
            on_screen = hit is not None and 0 <= hit[0] <= 1 and 0 <= hit[1] <= 1
            pos = filt(np.clip(hit, 0, 1), t0) if hit is not None else None
            if pos is not None:
                trail.append((t0, pos))

            # 點擊穩定只用在桌面操作；每半秒看一次前景是不是全螢幕程式
            if CLICK_STABILIZE and not CLICK_STABILIZE_IN_FULLSCREEN and t0 - stabilize_checked > 0.5:
                stabilize_checked = t0
                check = getattr(out, "fullscreen_app", None)
                try:
                    now_on = not (check() if check else False)
                except Exception:
                    now_on = True
                if now_on != stabilize:
                    stabilize, freeze = now_on, None
                    where = ""
                    try:                              # 記下這時候的前景視窗：遊戲被切到背景時，看得出是誰搶了前景
                        fg = out.foreground() if hasattr(out, "foreground") else None
                        if fg is not None:
                            where = f"　前景視窗：「{fg[0]}」（{fg[1]}）{fg[2][2]}×{fg[2][3]}，螢幕 {rect[2]}×{rect[3]}"
                    except Exception:
                        pass
                    log_event("點擊穩定：" + ("啟用（前景不是全螢幕程式）" if now_on else "停用（前景是全螢幕程式）") + where)
            elif not CLICK_STABILIZE or CLICK_STABILIZE_IN_FULLSCREEN:
                stabilize = CLICK_STABILIZE

            # 點擊穩定：有滑鼠鍵剛被按下時，把游標定在按下前一瞬間的位置
            mouse_held = any(a in Output.MOUSE for a in held.values())
            pressing = [n for n, a in BINDINGS.items() if n != "stick" and btn[n] and n not in held
                        and (OFFSCREEN_RELOAD if n == "trigger" and not on_screen and OFFSCREEN_RELOAD else a) in Output.MOUSE]
            if stabilize and pressing and pos is not None and not mouse_held:
                _, anchor = min(trail, key=lambda e: abs(e[0] - (t0 - CLICK_LOOKBACK)))
                if last_click is not None and t0 - last_click[0] < CLICK_REPEAT_WINDOW \
                        and np.linalg.norm((anchor - last_click[1]) * screen_px) < CLICK_RADIUS * screen_px[1]:
                    anchor = last_click[1]
                freeze, last_click = (t0, anchor), (t0, anchor)
            if freeze is not None and pos is not None and (
                    t0 - freeze[0] > CLICK_MAX_FREEZE
                    or np.linalg.norm((pos - freeze[1]) * screen_px) > CLICK_RADIUS * screen_px[1]
                    or not (mouse_held or pressing)):
                freeze = None
            if pos is not None:
                out.move(*(freeze[1] if freeze is not None else pos))
            for name, action in BINDINGS.items():
                if name == "stick":               # 搖桿鍵在上面另外處理
                    continue
                if btn[name] and name not in held:
                    if name == "trigger" and not on_screen and OFFSCREEN_RELOAD:
                        action = OFFSCREEN_RELOAD
                    hold(name, action)
                elif not btn[name] and name in held:
                    release(name)
            time.sleep(max(0.0, 1 / LOOP_HZ - (time.perf_counter() - t0)))
    except KeyboardInterrupt:
        pass
    finally:
        release_all()
        if tap_until is not None:
            out.press(BINDINGS["stick"], False)
        if adjust_mode:
            save_adjust("程式結束")
        if p2 is not None:
            p2.close()


# ───────────────────────── 自我測試（模擬） ─────────────────────────
def selftest(seed=0):
    rng = np.random.default_rng(seed)

    def rot(axis, deg):
        a, th = unit(np.array(axis, float)), math.radians(deg)
        K = np.array([[0, -a[2], a[1]], [a[2], 0, -a[0]], [-a[1], a[0], 0]])
        return np.eye(3) + math.sin(th) * K + (1 - math.cos(th)) * K @ K

    def rot_between(a, b):
        ax = np.cross(a, b)
        if np.linalg.norm(ax) < 1e-9:
            return np.eye(3)
        return rot(ax, math.degrees(math.atan2(np.linalg.norm(ax), a @ b)))

    # 真實世界：1.21 × 0.68 m（55 吋）的電視，稍微斜放
    Rs = rot([0, 1, 0], 20)
    o_t, u_t, v_t = np.array([0.5, 1.5, -2.0]), Rs @ [1.21, 0, 0], Rs @ [0, -0.68, 0]
    n_t = unit(np.cross(u_t, v_t))
    aim_t = rot([0, 1, 0], 3) @ rot([1, 0, 0], -35) @ np.array([0, 0, -1.0])   # 槍口相對手把往下 35°
    tip, noise_pos, noise_ang = 0.04, 0.003, 0.1    # 手把原點離螢幕 4cm；追蹤雜訊 3mm / 0.1°

    def pose_aiming(p, target):
        d = unit(target - p)
        R = rot(d, rng.uniform(-30, 30)) @ rot_between(aim_t, d)
        R = rot(rng.normal(size=3), rng.normal(0, noise_ang)) @ R
        return R, p + rng.normal(0, noise_pos, 3)

    corner = lambda s, t: o_t + s * u_t + t * v_t - n_t * tip + rng.normal(0, noise_pos, 3)
    o, u, v, resid = fit_screen(corner(0, 0), corner(1, 0), corner(1, 1), corner(0, 1))
    centre = o_t + 0.5 * u_t + 0.5 * v_t
    seat = lambda side: centre - n_t * 3.0 + unit(u_t) * side + np.array([0, -0.4, 0])  # 3m 外的沙發
    samples = [(*pose_aiming(seat(side), o_t + s * u_t + t * v_t), (s, t))
               for side in (-1.2, 1.2) for s, t in [(0.5, 0.5), (0.2, 0.25), (0.8, 0.75)]]
    aim, depth, spread = solve_aim(samples, o, u, v)

    def error_cm(depth_used, aim_used):
        o2 = shift_plane(o, u, v, depth_used)[0]
        errs = []
        for _ in range(2000):
            s, t = rng.uniform(0.05, 0.95, 2)
            R, p = pose_aiming(seat(rng.uniform(-1.5, 1.5)), o_t + s * u_t + t * v_t)
            h = intersect(o2, u, v, p, R @ aim_used)
            errs.append(np.linalg.norm((h[0] - s) * u_t + (h[1] - t) * v_t) * 100)
        return float(np.mean(errs)), float(np.percentile(errs, 95))

    aim0 = unit(np.mean([R.T @ unit(o + s * u + t * v - p) for R, p, (s, t) in samples], axis=0))
    print(f"角點殘差 {resid * 100:.2f} cm；估得槍口方向誤差 "
          f"{math.degrees(math.acos(min(1, aim @ aim_t))):.2f}°；深度修正 {depth * 100:.1f} cm（真值 {tip * 100:.0f}）")
    m0, p0 = error_cm(0.0, aim0)
    m1, p1 = error_cm(depth, aim)
    print(f"沙發各處落點誤差　無深度修正：平均 {m0:.1f} cm／95% {p0:.1f} cm　有深度修正：平均 {m1:.1f} cm／95% {p1:.1f} cm")
    assert intersect(o, u, v, seat(0), unit(seat(0) - centre)) is None, "背對螢幕應判為沒打中"
    assert m1 < 2.0 and m1 <= m0, "校正後誤差過大"
    print("自我測試通過")


# ───────────────────────── 診斷 ─────────────────────────
DIAG_FILE = BASE_DIR / "questgun_diag.txt"
WATCHED_PROCESSES = {
    "vrserver.exe": "SteamVR", "vrcompositor.exe": "SteamVR 合成器", "steam.exe": "Steam",
    "ovrserver_x64.exe": "Meta Quest Link 的背景服務", "oculusclient.exe": "Meta Quest Link 程式",
    "virtualdesktop.streamer.exe": "Virtual Desktop Streamer", "alvr dashboard.exe": "ALVR",
    "steamvr_desktop_game_theater.exe": "SteamVR 桌面劇院（舊版）",
}


def _run_cmd(args, timeout=25):
    import subprocess
    r = subprocess.run(args, capture_output=True, timeout=timeout, creationflags=0x08000000)   # 不跳出黑視窗
    return r.stdout.decode("utf-8", errors="replace") or r.stdout.decode("mbcs", errors="replace")


def diagnose(hand="right", seconds=4.0):
    """檢查「誰在用頭顯、頭顯裡在顯示什麼、這支程式佔多少資源、網路和防火牆」，結果存成文字檔。"""
    lines, notes = [], []
    add = lines.append
    add(f"QuestGun 診斷　{time.strftime('%Y-%m-%d %H:%M:%S')}　手把資料來源：{'頭顯直連' if SOURCE == 'link' else 'SteamVR'}")

    def section(title, fn):
        add(f"\n【{title}】")
        try:
            fn()
        except SystemExit as e:
            add(f"  無法檢查：{e}")
        except Exception as e:
            add(f"  檢查時出錯：{e!r}")

    def check_monitors():
        add(f"  用實體像素看螢幕：{DPI_STATUS}")
        monitors = monitor_info()
        chosen = pick_monitor(MONITOR_SETTING, monitors)
        for i, m in enumerate(monitors):
            mark = "　← 目前設定使用這個" + ("（自動選的）" if str(MONITOR_SETTING).lower() == "auto" else "") if i == chosen else ""
            add(f"  {i}：{monitor_label(m)}　位置 {m['rect'][0]},{m['rect'][1]}　{m['device']}{mark}")
        m = monitors[chosen]
        if abs(m["pixels"][0] / max(m["rect"][2], 1) - 1) > 0.02:
            notes.append(f"使用的螢幕實際是 {m['pixels'][0]}×{m['pixels'][1]}，但程式看到的是 {m['rect'][2]}×{m['rect'][3]}。"
                         "滑鼠位置仍然會換算正確，但多螢幕而且縮放比例不同時可能有偏差。")
        try:
            fg = Output(m["rect"], m["device"]).foreground()
            if fg is not None:
                add(f"  現在的前景視窗：「{fg[0]}」（{fg[1]}）{fg[2][2]}×{fg[2][3]}")
        except Exception:
            pass

    procs = {}                                   # pid → 程式名稱

    def check_processes():
        import csv
        import io
        for row in csv.reader(io.StringIO(_run_cmd(["tasklist", "/fo", "csv", "/nh"]))):
            if len(row) >= 2 and row[1].isdigit():
                procs[int(row[1])] = row[0]
        running = {n.lower() for n in procs.values()}
        for exe, label in WATCHED_PROCESSES.items():
            add(f"  {'執行中' if exe in running else '沒有執行'}　{label}（{exe}）")
        links = [l for e, l in WATCHED_PROCESSES.items() if e in running
                 and e in ("ovrserver_x64.exe", "virtualdesktop.streamer.exe", "alvr dashboard.exe")]
        if len(links) > 1:
            notes.append("同時有多個串流程式在執行：" + "、".join(links) + "。建議只留實際在用的那一個。")
        if SOURCE == "link":
            extra = [l for e, l in WATCHED_PROCESSES.items() if e in running
                     and e in ("vrserver.exe", "vrcompositor.exe", "virtualdesktop.streamer.exe", "ovrserver_x64.exe")]
            if extra:
                notes.append("現在是頭顯直連，不需要 SteamVR 和串流程式，但這些還開著：" + "、".join(extra)
                             + "。關掉可以省下顯卡和網路的負擔。")

    def check_steamvr():
        import ctypes as ct
        vr = VR(hand, "hmd")
        try:
            ovr, sysv = vr.ovr, vr.sys
            text = lambda i, prop: sysv.getStringTrackedDeviceProperty(i, prop)
            hmd = ovr.k_unTrackedDeviceIndex_Hmd
            driver = text(hmd, ovr.Prop_TrackingSystemName_String)
            add(f"  頭顯：{text(hmd, ovr.Prop_ManufacturerName_String)} {text(hmd, ovr.Prop_ModelNumber_String)}")
            add(f"  SteamVR 是透過哪個驅動連到頭顯：{driver}")
            add("    （oculus＝Meta Quest Link 或 Virtual Desktop；vrlink＝Steam Link；alvr＝ALVR）")
            level = int(sysv.getTrackedDeviceActivityLevel(hmd))
            add(f"  頭顯狀態：{ {0: '閒置', 1: '使用中', 2: '使用中（即將逾時）', 3: '待機', 4: '閒置逾時'}.get(level, level) }")
            if level in (3, 4):
                notes.append("頭顯目前是待機狀態，手把的位置不會更新。")
            add(f"  頭顯更新率：{sysv.getFloatTrackedDeviceProperty(hmd, ovr.Prop_DisplayFrequency_Float):.0f} Hz")

            pid = ovr.VRApplications().getCurrentSceneProcessId()
            if pid:
                try:
                    key = ovr.VRApplications().getApplicationKeyByProcessId(pid)
                except Exception:
                    key = "?"
                add(f"  頭顯裡正在顯示的程式：{procs.get(pid, '未知')}（pid {pid}，{key}）")
                notes.append(f"頭顯裡有程式在顯示畫面（{procs.get(pid, key)}）。這會讓顯卡多畫、多串流一份，"
                             "幀數會下降。只當感測器用時，頭顯裡應該是空白場景。")
            else:
                add("  頭顯裡正在顯示的程式：沒有（空白場景，負擔最小）")

            # 合成器的畫面時間：取樣一段時間，看 SteamVR 自己畫得順不順
            comp = ovr.VRCompositor()

            def timing():
                t = ovr.Compositor_FrameTiming()
                t.m_nSize = ct.sizeof(ovr.Compositor_FrameTiming)
                return t if comp.function_table.getFrameTiming(ct.byref(t), 0) else None
            first, gpu, dropped, t_start = timing(), [], 0, time.perf_counter()

            # 同時量這支程式自己讀取位置的花費
            cpu0, reads, read_ms, bad = time.process_time(), 0, [], {}
            while time.perf_counter() - t_start < seconds:
                t0 = time.perf_counter()
                if vr.read() is None:
                    bad[vr.problem] = bad.get(vr.problem, 0) + 1
                read_ms.append((time.perf_counter() - t0) * 1000)
                reads += 1
                if reads % 24 == 0:
                    ft = timing()
                    if ft is not None:
                        gpu.append(ft.m_flTotalRenderGpuMs)
                        dropped += ft.m_nNumDroppedFrames
                time.sleep(max(0.0, 1 / LOOP_HZ - (time.perf_counter() - t0)))
            wall = time.perf_counter() - t_start
            last = timing()
            if first is not None and last is not None:
                add(f"  SteamVR 合成器：約 {(last.m_nFrameIndex - first.m_nFrameIndex) / wall:.0f} 張／秒，"
                    f"顯卡每張 {np.mean(gpu):.1f} 毫秒，取樣中掉幀 {dropped} 次")
            else:
                add("  SteamVR 合成器：拿不到畫面時間資料")

            add(f"\n【這支程式的負擔（取樣 {wall:.0f} 秒）】")
            cpu = (time.process_time() - cpu0) / wall * 100
            add(f"  每秒讀取 {reads / wall:.0f} 次，每次平均 {np.mean(read_ms):.2f} 毫秒，最久 {np.max(read_ms):.1f} 毫秒")
            add(f"  佔用 CPU：一顆核心的 {cpu:.0f}%　不使用顯卡")
            for reason, n in bad.items():
                add(f"  有 {n} 次讀不到可用的位置：{reason}")
            if cpu > 40:
                notes.append(f"這支程式佔了一顆核心的 {cpu:.0f}%，比預期高。可以把 LOOP_HZ 從 {LOOP_HZ} 調低。")
            if bad:
                notes.append("追蹤資料有中斷：" + "；".join(f"{r}（{n} 次）" for r, n in bad.items()))
        finally:
            vr.close()

    def check_link():
        vr = LinkVR(hand)
        try:
            conn = vr.conn
            add(f"  頭顯位址：{conn.peer[0] if conn.peer else '未知'}（{'設定裡指定的' if conn.host else '自動找到的'}）")
            time.sleep(0.3)
            with conn.lock:
                conn.arrivals.clear()
                count0, lost0 = conn.count, conn.lost
            cpu0, reads, read_ms, bad, t_start = time.process_time(), 0, [], {}, time.perf_counter()
            while time.perf_counter() - t_start < seconds:
                t0 = time.perf_counter()
                if vr.read() is None:
                    bad[vr.problem] = bad.get(vr.problem, 0) + 1
                read_ms.append((time.perf_counter() - t0) * 1000)
                reads += 1
                time.sleep(max(0.0, 1 / LOOP_HZ - (time.perf_counter() - t0)))
            wall = time.perf_counter() - t_start
            with conn.lock:
                got, lost, times = conn.count - count0, conn.lost - lost0, list(conn.arrivals)
            st, _ = conn.get()
            gaps = np.diff(times) * 1000 if len(times) > 1 else np.array([0.0])
            add(f"  頭顯更新率：{st['hz']:.0f} Hz　收到 {got / wall:.0f} 包／秒　遺失 {lost} 包")
            add(f"  兩包之間的間隔：平均 {np.mean(gaps):.1f} 毫秒，最久 {np.max(gaps):.1f} 毫秒")
            add(f"  頭顯裡的程式：{'運作中' if st['flags'] & LINK_RUNNING else '沒有運作'}、"
                f"{'在前景' if st['flags'] & LINK_FOCUSED else '不在前景'}"
                f"　姿態取樣時間：{'現在' if st['flags'] & 8 else '系統預測的顯示時間'}")
            add(f"  頭顯移動速度：每秒 {st['hmd_speed'][0] * 100:.1f} 公分、{math.degrees(st['hmd_speed'][1]):.1f} 度"
                "（固定放著時應該接近 0）")
            for name, h in zip(("左手把", "右手把"), st["hands"]):
                if not h["flags"] & LINK_ACTIVE:
                    add(f"  {name}：沒有連上")
                else:
                    need = LINK_POS_VALID | LINK_ORI_VALID | LINK_POS_TRACKED
                    tracked = (h["flags"] & need) == need
                    add(f"  {name}：{'追蹤正常' if tracked else '追蹤遺失'}（狀態碼 {h['flags']:#04x}），"
                        f"離頭顯 {np.linalg.norm(h['pose'][:3]) * 100:.0f} 公分")

            add(f"\n【這支程式的負擔（取樣 {wall:.0f} 秒）】")
            cpu = (time.process_time() - cpu0) / wall * 100
            add(f"  每秒讀取 {reads / wall:.0f} 次，每次平均 {np.mean(read_ms):.2f} 毫秒，最久 {np.max(read_ms):.1f} 毫秒")
            add(f"  佔用 CPU：一顆核心的 {cpu:.0f}%　不使用顯卡")
            for reason, n in bad.items():
                add(f"  有 {n} 次讀不到可用的位置：{reason}")
            if st["hz"] > 0 and got / wall < 0.9 * st["hz"]:
                notes.append(f"頭顯每秒送 {st['hz']:.0f} 包，但只收到 {got / wall:.0f} 包。無線網路可能不穩。")
            if np.max(gaps) > 50:
                notes.append(f"手把資料中斷過 {np.max(gaps):.0f} 毫秒。偶爾一次沒關係，常常發生的話準心會頓。")
            if st["hmd_speed"][0] > 0.05 or st["hmd_speed"][1] > 0.3:
                notes.append("頭顯正在移動。頭顯要放在固定的地方，不能戴著或拿著。")
            if cpu > 40:
                notes.append(f"這支程式佔了一顆核心的 {cpu:.0f}%，比預期高。可以把 LOOP_HZ 從 {LOOP_HZ} 調低。")
            if bad:
                notes.append("手把資料有中斷：" + "；".join(f"{r}（{n} 次）" for r, n in bad.items()))
        finally:
            vr.close()

    def check_network():
        ps = ("[Console]::OutputEncoding=[Text.Encoding]::UTF8; "
              "Get-NetConnectionProfile | ForEach-Object { '  網路 ' + $_.Name + '（' + $_.InterfaceAlias + '）：' + $_.NetworkCategory }; "
              "'  防火牆放行的相關規則（名稱｜適用的網路類型）：'; "
              "Get-NetFirewallRule -Enabled True -Direction Inbound -Action Allow | "
              "Where-Object { $_.DisplayName -match 'Steam|Virtual Desktop|Oculus|Meta Quest|ALVR' } | "
              "ForEach-Object { '    ' + $_.DisplayName + '｜' + $_.Profile } | Sort-Object -Unique")
        out = _run_cmd(["powershell", "-NoProfile", "-Command", ps], timeout=40).rstrip()
        add(out if out.strip() else "  沒有取得資料")
        if "Private" in out.split("防火牆")[0] and "Steam" in out:
            rules = [l for l in out.splitlines() if l.startswith("    ") and "Steam" in l]
            if rules and not any(("Private" in l.split("｜")[-1]) or ("Any" in l.split("｜")[-1]) for l in rules):
                notes.append("目前網路是私人（Private），但 Steam 的防火牆規則都沒有包含私人網路。這會讓串流連線被擋。")

    section("螢幕", check_monitors)
    section("相關程式", check_processes)
    if SOURCE == "link":
        section("QuestGun Link（頭顯直連）", check_link)
    else:
        section("SteamVR 與頭顯", check_steamvr)
    section("網路與防火牆", check_network)
    add("\n【可能有問題的地方】")
    lines.extend(f"  - {n}" for n in notes) if notes else add("  沒有發現明顯的問題。")
    report = "\n".join(lines)
    try:
        DIAG_FILE.write_text(report, encoding="utf-8")
    except Exception as e:
        report += f"\n（診斷檔寫入失敗：{e}）"
    print(report)
    return report


def _link_button_state(vr):
    """按鍵測試用：把頭顯直連送來的原始按鍵資料，和這支程式據此會送出什麼，寫成一行文字。"""
    st, age = vr.conn.get()
    if st is None or age > 0.3:
        return "收不到頭顯的資料"
    h = st["hands"][vr.index]
    if not h["flags"] & LINK_ACTIVE:
        return "找不到手把"
    pressed = [name for bit, name in LINK_BUTTONS.items() if h["buttons"] & bit]
    analog = {"扳機": round(h["trigger"], 1), "側握": round(h["squeeze"], 1),
              "搖桿": (round(h["stick"][0], 1), round(h["stick"][1], 1))}
    big = {k: v for k, v in analog.items() if (max(abs(v[0]), abs(v[1])) if isinstance(v, tuple) else v) >= 0.5}
    seen = {"trigger": vr._analog("trigger", h["trigger"], False), "grip": vr._analog("grip", h["squeeze"], False),
            "a": bool(h["buttons"] & 1), "b": bool(h["buttons"] & 2), "stick": bool(h["buttons"] & 4)}
    sends = [f"{n}→{BINDINGS[n]}" for n, on in seen.items() if on]
    return f"原始按鍵 {pressed or '無'}　類比 {big or '無'}　程式判定並會送出 {sends or '無'}"


def button_test(hand="right", seconds=25.0):
    """按鍵測試：記錄 SteamVR（或頭顯直連）回報的原始按鍵資料，和這支程式據此會送出什麼。不會真的送出滑鼠或鍵盤。"""
    names = {0: "System", 1: "ApplicationMenu", 2: "Grip", 7: "A", 32: "Axis0(搖桿)", 33: "Axis1(扳機)",
             34: "Axis2", 35: "Axis3", 36: "Axis4"}
    out_file = BASE_DIR / "questgun_buttons.txt"
    lines = [f"QuestGun 按鍵測試　{time.strftime('%Y-%m-%d %H:%M:%S')}"]

    def add(text):
        lines.append(text)
        print(text)

    class XGamepad(ctypes.Structure):
        _fields_ = [("buttons", ctypes.c_ushort), ("lt", ctypes.c_ubyte), ("rt", ctypes.c_ubyte),
                    ("lx", ctypes.c_short), ("ly", ctypes.c_short), ("rx", ctypes.c_short), ("ry", ctypes.c_short)]

    class XState(ctypes.Structure):
        _fields_ = [("packet", ctypes.c_uint), ("pad", XGamepad)]

    xinput = None
    for dll in ("xinput1_4", "xinput1_3", "xinput9_1_0"):
        try:
            xinput = getattr(ctypes.windll, dll)
            break
        except Exception:
            pass

    def pads():
        """目前接著的 XInput 遊戲手把狀態：{槽位: 摘要字串}"""
        found = {}
        if xinput is None:
            return found
        for slot in range(4):
            st = XState()
            if xinput.XInputGetState(slot, ctypes.byref(st)) == 0:
                g = st.pad
                sticks = [round(v / 32768, 1) for v in (g.lx, g.ly, g.rx, g.ry)]
                found[slot] = (f"按鍵 0x{g.buttons:04X} LT {g.lt} RT {g.rt}"
                               + (f" 搖桿 {sticks}" if any(abs(v) >= 0.5 for v in sticks) else ""))
        return found

    try:
        first = pads()
        add("電腦上接著的遊戲手把（XInput）：" + (f"{len(first)} 支，槽位 {sorted(first)}" if first else "沒有"))
        if first:
            add("  有遊戲手把存在時，要留意它是不是 VR 手把被模擬出來的；是的話遊戲會同時收到手把和滑鼠兩種輸入。")
    except Exception as e:
        add(f"遊戲手把檢查失敗：{e!r}")

    link = SOURCE == "link"
    vr = LinkVR(hand) if link else VR(hand, "room")
    try:
        ovr, sysv = (None, None) if link else (vr.ovr, vr.sys)
        print(f"\n接下來 {seconds:.0f} 秒，請拿著手把「依序各按一下」，每顆按完放開再按下一顆：")
        print("  扳機 → 側握鍵 → A（或 X）→ B（或 Y）→ 按下搖桿 → 把搖桿往上推一下")
        print("  做完還有時間的話，照平常玩的方式多按幾次側握鍵（換彈的動作）\n")
        last, t_start = None, time.perf_counter()
        while time.perf_counter() - t_start < seconds:
            idx = None if link else sysv.getTrackedDeviceIndexForControllerRole(vr.role)
            if link:
                state = _link_button_state(vr)
            elif idx == ovr.k_unTrackedDeviceIndexInvalid:
                state = "找不到手把"
            else:
                ok, st = sysv.getControllerState(idx)
                bits = int(st.ulButtonPressed) if ok else 0
                pressed = [names.get(b, f"bit{b}") for b in range(64) if bits >> b & 1]
                axes = [(round(st.rAxis[i].x, 1), round(st.rAxis[i].y, 1)) for i in range(5)]
                big = {f"軸{i}": a for i, a in enumerate(axes) if abs(a[0]) >= 0.5 or abs(a[1]) >= 0.5}
                bit = lambda b: bool(bits >> b & 1)
                seen = {"trigger": vr._analog("trigger", st.rAxis[1].x, bit(ovr.k_EButton_SteamVR_Trigger)),
                        "grip": vr._analog("grip", st.rAxis[2].x, bit(ovr.k_EButton_Grip)),
                        "a": bit(ovr.k_EButton_A), "b": bit(ovr.k_EButton_ApplicationMenu),
                        "stick": bit(ovr.k_EButton_SteamVR_Touchpad)}
                sends = [f"{n}→{BINDINGS[n]}" for n, on in seen.items() if on]
                state = (f"原始按鍵 {pressed or '無'}　軸 {big or '無'}　"
                         f"程式判定並會送出 {sends or '無'}") if ok else "讀不到手把狀態"
                try:
                    active = {k: v for k, v in pads().items() if not v.startswith("按鍵 0x0000 LT 0 RT 0") or "搖桿" in v}
                    if active:
                        state += f"　｜遊戲手把同時有反應 {active}"
                except Exception:
                    pass
            if state != last:
                add(f"  {time.perf_counter() - t_start:5.1f}s　{state}")
                last = state
            time.sleep(0.01)
    finally:
        vr.close()
    try:
        out_file.write_text("\n".join(lines), encoding="utf-8")
        print(f"\n已存到 {out_file.name}")
    except Exception as e:
        print(f"寫入失敗：{e}")
    return out_file.name


# ───────────────────────── 設定視窗 ─────────────────────────
DEFAULT_SETTINGS = {"monitor": "auto", "tv_inch": "", "hand": "right", "stability": 3, "response": 3,
                    "adjust_speed": 8.0, "sens_x": 1.0, "sens_y": 1.0, "predict_ms": 0, "offscreen_reload": True,
                    "habit_correction": False, "click_stabilize": True, "trigger_point": 0.5,
                    "two_player": False, "p2_stick_aim": False, "p2_bindings": dict(P2_BINDINGS),
                    "source": "steamvr", "link_host": "", "link_rate": 90}


def load_settings():
    s = dict(DEFAULT_SETTINGS)
    try:
        s.update({k: v for k, v in json.loads(SETTINGS_FILE.read_text(encoding="utf-8")).items() if k in s})
    except Exception:
        pass
    if s["adjust_speed"] == 4.0:                # 舊版預設值，當時的微調手勢幾乎沒作用，改用新的預設
        s["adjust_speed"] = DEFAULT_SETTINGS["adjust_speed"]
    if s.get("p2_bindings") == {"trigger": "RT", "grip": "X", "a": "A", "b": "B", "stick": "START"}:
        s["p2_bindings"] = dict(P2_BINDINGS)    # 第一版的預設值是猜的；設定檔裡還是那一組的話，換成對過遊戲的配置
    return s


def save_settings(s):
    try:
        SETTINGS_FILE.write_text(json.dumps(s, indent=2, ensure_ascii=False), encoding="utf-8")
    except Exception as e:
        print(f"設定寫入失敗：{e}")


def apply_settings(s):
    """把設定視窗的數值換成程式內部使用的參數。"""
    global SMOOTH_MIN_CUTOFF, SMOOTH_BETA, AIM_ADJUST_DEG_PER_SEC, TV_DIAGONAL_INCH, OFFSCREEN_RELOAD, SENS_X, SENS_Y
    global HABIT_CORRECTION
    HABIT_CORRECTION = bool(s["habit_correction"])
    global CLICK_STABILIZE, TRIGGER_POINT
    CLICK_STABILIZE = bool(s["click_stabilize"])
    global P2_STICK_AIM, P2_BINDINGS, MONITOR_SETTING
    MONITOR_SETTING = s.get("monitor", "auto")
    select_source(s.get("source"), s.get("link_host"), s.get("link_rate"))
    P2_STICK_AIM = bool(s.get("p2_stick_aim", False))
    if isinstance(s.get("p2_bindings"), dict):
        P2_BINDINGS = valid_p2_bindings(s["p2_bindings"])
    TRIGGER_POINT = min(max(float(s["trigger_point"]), 0.1), 0.95)
    SMOOTH_MIN_CUTOFF = 3.0 / max(float(s["stability"]), 0.5)      # 穩定度 3 → 1.0（原本的預設值）
    SMOOTH_BETA = 10.0 * float(s["response"]) / 3.0                # 跟手度 3 → 10.0（原本的預設值）
    AIM_ADJUST_DEG_PER_SEC = float(s["adjust_speed"])
    SENS_X, SENS_Y = float(s["sens_x"]), float(s["sens_y"])
    OFFSCREEN_RELOAD = "right" if s["offscreen_reload"] else None
    try:
        TV_DIAGONAL_INCH = float(s["tv_inch"]) or None
    except (TypeError, ValueError):
        TV_DIAGONAL_INCH = None


class SettingsWindow:
    """啟動時的設定視窗。按「開始」後視窗會關閉並開始運作，按 F10 結束運作後會再回到這個視窗。"""

    def __init__(self, settings, monitors, message=""):
        import tkinter as tk
        from tkinter import ttk
        monitors = [as_monitor(m) for m in monitors]
        self.s, self.monitors, self.action = settings, monitors, None
        root = self.root = tk.Tk()
        root.title("QuestGun 設定")
        root.resizable(False, False)
        root.option_add("*Font", ("Microsoft JhengHei", 10))
        root.protocol("WM_DELETE_WINDOW", lambda: self.finish(None))
        frm = ttk.Frame(root, padding=16)
        frm.grid()
        self.vars, row = {}, 0

        def add(label, widget, hint=""):
            nonlocal row
            ttk.Label(frm, text=label).grid(row=row, column=0, sticky="w", pady=4)
            widget.grid(row=row, column=1, sticky="we", padx=10)
            ttk.Label(frm, text=hint, foreground="#666666").grid(row=row, column=2, sticky="w")
            row += 1

        def slider(key, lo, hi, step, label, hint):
            var = self.vars[key] = tk.DoubleVar(value=float(settings[key]))
            add(label, tk.Scale(frm, variable=var, from_=lo, to=hi, resolution=step, orient="horizontal",
                                length=220, highlightthickness=0), hint)

        # 第一項是「自動」，後面是偵測到的每一個螢幕
        auto = pick_monitor("auto", monitors)
        names = [f"自動：{monitor_label(monitors[auto])}"] + [f"{i}：{monitor_label(m)}" for i, m in enumerate(monitors)]
        self.monitor_box = ttk.Combobox(frm, values=names, state="readonly", width=max(26, min(64, max(map(len, names)) + 8)))
        is_auto = str(settings["monitor"]).strip().lower() == "auto"
        self.monitor_box.current(0 if is_auto else pick_monitor(settings["monitor"], monitors) + 1)
        add("遊戲顯示在哪個螢幕", self.monitor_box, "" if len(monitors) > 1 else "只偵測到一個螢幕")
        self.vars["tv_inch"] = tk.StringVar(value=str(settings["tv_inch"]))
        guess = monitors[auto if is_auto else pick_monitor(settings["monitor"], monitors)]["inch"]
        add("電視尺寸（吋）", ttk.Entry(frm, textvariable=self.vars["tv_inch"], width=8),
            "校正時核對用，可留空" + (f"（螢幕自己回報約 {guess:.0f} 吋，不一定準）" if guess else ""))
        self.hand_box = ttk.Combobox(frm, values=["右手", "左手"], state="readonly", width=8)
        self.hand_box.current(0 if settings["hand"] == "right" else 1)
        add("用哪一支手把", self.hand_box)
        self.source_box = ttk.Combobox(frm, values=["SteamVR（經串流程式）", "頭顯直連（QuestGun Link）"],
                                       state="readonly", width=26)
        self.source_box.current(1 if settings.get("source") == "link" else 0)
        add("手把資料來源", self.source_box, "直連不需要開 SteamVR 和串流程式")
        self.vars["link_host"] = tk.StringVar(value=str(settings.get("link_host", "")))
        add("頭顯的 IP（直連用）", ttk.Entry(frm, textvariable=self.vars["link_host"], width=16), "留空會自動尋找")
        slider("stability", 1, 10, 1, "穩定度", "越大越不抖，但靜止時較黏")
        slider("response", 1, 10, 1, "跟手度", "越大快速甩槍時越跟手")
        slider("sens_x", 0.5, 1.5, 0.01, "左右移動幅度", "1.00＝槍口實際指向，改了就不是")
        slider("sens_y", 0.5, 1.5, 0.01, "上下移動幅度", "1.00＝槍口實際指向，改了就不是")
        slider("adjust_speed", 1, 30, 1, "準心調整速度（度／秒）", "調整模式中推搖桿時")
        slider("predict_ms", 0, 60, 5, "延遲補償（毫秒）", "覺得準心慢半拍時加大")
        slider("trigger_point", 0.2, 0.9, 0.05, "扳機觸發點", "越小越淺就擊發，連射越快")
        self.vars["offscreen_reload"] = tk.BooleanVar(value=bool(settings["offscreen_reload"]))
        add("畫面外扣扳機", ttk.Checkbutton(frm, text="改送右鍵（換彈）", variable=self.vars["offscreen_reload"]))
        self.vars["click_stabilize"] = tk.BooleanVar(value=bool(settings["click_stabilize"]))
        add("點擊穩定", ttk.Checkbutton(frm, text="啟用", variable=self.vars["click_stabilize"]),
            "按下時游標定住，圖示才點得開；全螢幕遊戲中自動停用")
        self.vars["habit_correction"] = tk.BooleanVar(value=bool(settings["habit_correction"]))
        add("瞄準習慣修正", ttk.Checkbutton(frm, text="啟用", variable=self.vars["habit_correction"]),
            "依校正者的習慣縮放準心，換人玩請關閉")

        self.vars["two_player"] = tk.BooleanVar(value=bool(settings.get("two_player", False)))
        add("雙人模式（2P）", ttk.Checkbutton(frm, text="啟用", variable=self.vars["two_player"]),
            "另一支手把當 2P；需要 vgamepad 和 2P 版的遊戲外掛")

        if CALIB_FILE.exists():
            when = time.strftime("%m/%d %H:%M", time.localtime(CALIB_FILE.stat().st_mtime))
            status = f"已有校正資料（{when}）。頭顯被移動過的話，請按「重新校正」。"
        else:
            status = "還沒有校正資料，按「開始」會先進行校正。"
        status = ("頭顯直連：" if SOURCE == "link" else "SteamVR：") + status + "兩種來源各有自己的校正。"
        ttk.Label(frm, text=status).grid(row=row, column=0, columnspan=3, sticky="w", pady=(12, 0))
        if message:
            ttk.Label(frm, text=message, foreground="#cc0000", wraplength=560, justify="left").grid(
                row=row + 1, column=0, columnspan=3, sticky="w", pady=(6, 0))
        btns = ttk.Frame(frm)
        btns.grid(row=row + 2, column=0, columnspan=3, pady=(14, 8))
        for col, (text, action) in enumerate((("開始", "start"), ("重新校正", "calibrate"), ("校正 2P", "calibrate2"),
                                              ("診斷", "diagnose"), ("按鍵測試", "buttons"), ("結束", None))):
            ttk.Button(btns, text=text, width=10, command=lambda a=action: self.finish(a)).grid(row=0, column=col, padx=5)
        ttk.Label(frm, foreground="#666666", justify="left", text=(
            "開始前：頭顯固定放好並保持喚醒。來源選 SteamVR 要先開 SteamVR；選頭顯直連要先在頭顯裡開 QuestGun Link。\n"
            "運作中：F8 暫停／恢復　F9 重新校正　F10 回到這個視窗\n"
            "手把：扳機＝左鍵　側握＝右鍵　A／X＝中鍵　B／Y＝右鍵　短按搖桿＝鍵盤 5\n"
            "調準心：按住搖桿 3 秒（嗶一聲）進入調整模式，推搖桿移動準心，\n"
            "　　　　再按住搖桿 3 秒（嗶兩聲）存檔並退出\n"
            "2P（另一支手把）：扳機＝RT 開槍　側握＝LT 換彈　X／A 鍵＝A 確認、復活　Y／B 鍵＝X 買接關幣　按搖桿＝START\n"
            "　　　　要改對應，編輯 questgun_settings.json 裡的 p2_bindings")).grid(row=row + 3, column=0, columnspan=3, sticky="w")

    def finish(self, action):
        s = self.s
        chosen = self.monitor_box.current()
        s["monitor"] = "auto" if chosen <= 0 else chosen - 1
        s["hand"] = "left" if self.hand_box.current() == 1 else "right"
        s["source"] = "link" if self.source_box.current() == 1 else "steamvr"
        for key, var in self.vars.items():
            s[key] = var.get().strip() if key in ("tv_inch", "link_host") else var.get()
        self.action = action
        self.root.destroy()

    def show(self):
        self.root.mainloop()
        return self.action


def session(rect, hand, anchor, predict_ms, force_calibrate, freeze_check=True, two_player=False, calibrate_two=False,
            device=""):
    """連上手把資料來源（SteamVR 或頭顯直連），需要時先校正，然後開始運作，直到按 F10。
    two_player：另一支手把當 2P。calibrate_two：重做 2P 的瞄準校正（1P 的不動）。
    device：目標螢幕在 Windows 裡的裝置名稱，用來認螢幕，以及在解析度改變時跟著更新。"""
    global TARGET_DEVICE
    TARGET_DEVICE = device
    vr = open_vr(hand, anchor)
    anchor = vr.anchor                      # 頭顯直連時是 "link"
    vr.freeze_check = freeze_check
    vr.predict = predict_ms / 1000.0
    vr2 = None
    try:
        cal, previous = None, None
        if CALIB_FILE.exists():
            try:
                previous = json.loads(CALIB_FILE.read_text(encoding="utf-8"))
            except Exception:
                previous = None
        if previous is not None and not force_calibrate:
            cal = previous
            if not same_screen(cal, rect, device) or cal.get("anchor", "room") != anchor:
                print("螢幕或基準設定和上次校正時不同，重新校正。")
                cal, previous = None, None          # 換了螢幕，2P 的校正也一起重做
            elif device and cal.get("monitor_id") != device:
                cal["monitor_id"] = device          # 舊的校正檔沒有記螢幕名稱，補上；之後換解析度就不用重新校正
                CALIB_FILE.write_text(json.dumps(cal, indent=2), encoding="utf-8")
        if cal is None:
            cal = calibrate_keep_p2(vr, rect, previous)
        if two_player:
            other = "left" if hand == "right" else "right"
            vr2 = open_vr(other, anchor, share=vr)
            vr2.freeze_check, vr2.predict = freeze_check, vr.predict
            if calibrate_two or not cal.get("p2") or cal["p2"].get("hand") != other:
                cal = calibrate_p2(vr2, rect, cal)
        run(vr, Output(rect, device), cal, rect, vr2)
    finally:
        vr.close()


def gui_main():
    win_setup()
    settings, message = load_settings(), ""
    while True:
        monitors = monitor_info()
        select_source(settings.get("source"), settings.get("link_host"), settings.get("link_rate"))   # 視窗要顯示對應的校正狀態
        action = SettingsWindow(settings, monitors, message).show()
        save_settings(settings)
        if action is None:
            return
        apply_settings(settings)
        message = ""
        if action == "diagnose":
            print("診斷中，大約需要 10 秒……")
            try:
                diagnose(settings["hand"])
                message = f"診斷完成，結果在終端機視窗裡，也存成了 {DIAG_FILE.name}。"
            except Exception as e:
                message = f"診斷失敗：{e!r}"
            continue
        if action == "buttons":
            try:
                message = f"按鍵測試完成，結果已存成 {button_test(settings['hand'])}。"
            except SystemExit as e:
                message = str(e) if isinstance(e.code, str) else "按鍵測試沒有完成。"
            except Exception as e:
                message = f"按鍵測試失敗：{e!r}"
            continue
        try:
            target = monitors[pick_monitor(settings["monitor"], monitors)]
            print("使用的螢幕：" + monitor_label(target))
            session(target["rect"], settings["hand"], "hmd", float(settings["predict_ms"]), action == "calibrate",
                    two_player=bool(settings.get("two_player")) or action == "calibrate2",
                    calibrate_two=action == "calibrate2", device=target["device"])
        except SystemExit as e:                # 連不上 SteamVR、取消校正等，回到設定視窗顯示原因
            message = str(e) if isinstance(e.code, str) else ""
        except Exception as e:
            import traceback
            traceback.print_exc()
            message = f"發生錯誤：{e!r}"


# ───────────────────────── 安裝遊戲外掛 ─────────────────────────
GAME_FOLDER = "THE HOUSE OF THE DEAD Remake"      # 遊戲在 Steam 遊戲庫裡的資料夾名稱
PLUGIN_DLL = "QuestGunAbsoluteAim.dll"


def parse_library_folders(vdf_path):
    """讀 Steam 的 libraryfolders.vdf，回傳裡面列的遊戲庫資料夾。讀不到就回傳空的清單。"""
    import re
    try:
        text = Path(vdf_path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    return [Path(m.replace("\\\\", "\\")) for m in re.findall(r'"path"\s+"([^"]+)"', text)]


def steam_libraries():
    """這台電腦上所有的 Steam 遊戲庫資料夾：從登錄檔找 Steam 裝在哪裡，再讀它的遊戲庫清單。"""
    roots = []
    try:
        import winreg
        for hive, key, value in ((winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", "SteamPath"),
                                 (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath"),
                                 (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Valve\Steam", "InstallPath")):
            try:
                with winreg.OpenKey(hive, key) as k:
                    roots.append(winreg.QueryValueEx(k, value)[0])
            except OSError:
                pass
    except ImportError:
        pass
    roots += [r"C:\Program Files (x86)\Steam", r"C:\Program Files\Steam"]
    libs, seen = [], set()
    for root in roots:
        root = Path(root)
        for lib in [root] + parse_library_folders(root / "steamapps" / "libraryfolders.vdf"):
            if str(lib).lower() not in seen and (lib / "steamapps").is_dir():
                seen.add(str(lib).lower())
                libs.append(lib)
    return libs


def find_game(folder=GAME_FOLDER, libraries=None):
    """在 Steam 的各個遊戲庫裡找遊戲資料夾，找不到回傳 None。"""
    for lib in (steam_libraries() if libraries is None else libraries):
        game = Path(lib) / "steamapps" / "common" / folder
        if game.is_dir():
            return game
    return None


def install_plugin(version, game_dir=None):
    """把 plugin/<version>/ 裡的外掛複製進遊戲的 BepInEx\\plugins。成功時回傳說明文字，做不到時用 SystemExit 說明原因。"""
    import shutil
    source = BASE_DIR / "plugin" / version / PLUGIN_DLL
    if not source.is_file():
        have = sorted(d.name for d in (BASE_DIR / "plugin").glob("*") if (d / PLUGIN_DLL).is_file())
        raise SystemExit(f"找不到 {source}。有的版本：{'、'.join(have) or '沒有'}")
    game = Path(game_dir) if game_dir else find_game()
    if game is None or not game.is_dir():
        raise SystemExit(f"找不到遊戲資料夾「{GAME_FOLDER}」。請用 --game-dir 指定遊戲裝在哪裡，"
                         "或把遊戲資料夾拖到 .bat 檔上。")
    plugins = game / "BepInEx" / "plugins"
    if not plugins.is_dir():
        raise SystemExit(f"遊戲資料夾裡沒有 BepInEx\\plugins：{game}\n請先安裝 BepInEx 5.4.x，執行一次遊戲讓它建立資料夾，再回來執行這一步。")
    try:
        shutil.copyfile(source, plugins / PLUGIN_DLL)
    except OSError as e:
        raise SystemExit(f"複製失敗：{e}\n遊戲開著的話請先關掉；裝在 Program Files 底下時，可能要用系統管理員身分執行。")
    return f"已把外掛 {version} 裝進 {plugins}"


# ───────────────────────── 進入點 ─────────────────────────
def main():
    ap = argparse.ArgumentParser(description="把 Meta Quest 的手把當成 PC 光槍")
    ap.add_argument("--calibrate", action="store_true", help="重新校正")
    ap.add_argument("--hand", choices=["right", "left"], default="right")
    ap.add_argument("--monitor", default="auto", help="螢幕編號（見 --list-monitors），或 auto：自動選最大的螢幕")
    ap.add_argument("--list-monitors", action="store_true")
    ap.add_argument("--anchor", choices=["hmd", "room"], default="hmd",
                    help="hmd：頭顯固定放著當基準（預設）；room：用房間座標，頭顯可以戴著但原點不能被重設")
    ap.add_argument("--habit-correction", action="store_true", help="啟用瞄準習慣修正（預設關閉）")
    ap.add_argument("--allow-frozen-hmd", action="store_true", help="關掉「頭顯位置資料停住」的檢查")
    ap.add_argument("--predict-ms", type=float, default=0.0, help="姿態預測毫秒數，用來抵銷串流延遲")
    ap.add_argument("--tv-inch", type=float, default=None, help="電視對角線吋數，校正時用來核對量到的螢幕大小")
    ap.add_argument("--two-player", action="store_true", help="雙人模式：另一支手把當 2P（需要 vgamepad 和 2P 版遊戲外掛）")
    ap.add_argument("--calibrate-p2", action="store_true", help="重做 2P 的瞄準校正")
    ap.add_argument("--source", choices=["steamvr", "link"], default="steamvr",
                    help="手把資料來源。link：頭顯裡的 QuestGun Link 直接送來，不需要 SteamVR")
    ap.add_argument("--link-host", default="", help="頭顯的 IP（--source link 時用）。不給就自動尋找")
    ap.add_argument("--link-rate", type=int, default=90, help="直連時請頭顯使用的更新率（Hz）")
    ap.add_argument("--install-plugin", metavar="VERSION", help="把 plugin/VERSION 裡的遊戲外掛裝進死亡鬼屋重製版，例如 v1.1.0-2P")
    ap.add_argument("--game-dir", default="", help="遊戲資料夾。不給就從 Steam 的遊戲庫清單裡找")
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--buttons", action="store_true", help="按鍵測試：記錄每顆鍵的原始資料和程式會送出什麼")
    ap.add_argument("--diagnose", action="store_true", help="檢查 SteamVR、頭顯連線、程式負擔、網路與防火牆")
    try:
        sys.stdout.reconfigure(errors="replace")
    except Exception:
        pass
    if len(sys.argv) == 1 and sys.platform == "win32":      # 不帶參數（例如雙擊 exe）：開設定視窗
        return gui_main()
    args = ap.parse_args()
    global TV_DIAGONAL_INCH, HABIT_CORRECTION
    TV_DIAGONAL_INCH = args.tv_inch or TV_DIAGONAL_INCH
    HABIT_CORRECTION = args.habit_correction

    if args.selftest:
        return selftest()
    if args.install_plugin:
        print(install_plugin(args.install_plugin, args.game_dir or None))
        return
    if sys.platform != "win32":
        sys.exit("除了 --selftest 以外，只能在 Windows 上執行。")
    win_setup()
    select_source(args.source, args.link_host, args.link_rate)
    if args.diagnose:
        diagnose(args.hand)
        return
    if args.buttons:
        button_test(args.hand)
        return
    monitors = monitor_info()
    if args.list_monitors:
        auto = pick_monitor("auto", monitors)
        for i, m in enumerate(monitors):
            print(f"{i}: {monitor_label(m)}　位置 {m['rect'][0]},{m['rect'][1]}{'　← auto 會選這個' if i == auto else ''}")
        return
    target = monitors[pick_monitor(args.monitor, monitors)]
    print("使用的螢幕：" + monitor_label(target))
    session(target["rect"], args.hand, args.anchor, args.predict_ms, args.calibrate,
            freeze_check=not args.allow_frozen_hmd, two_player=args.two_player or args.calibrate_p2,
            calibrate_two=args.calibrate_p2, device=target["device"])


if __name__ == "__main__":
    main()
