// QuestGun Link 的封包格式。PC 端的對應定義在 questgun.py（LINK_STATE、LINK_HELLO、LINK_HAPTIC）。
// 全部小端序、沒有對齊用的填充。頭顯在 UDP 28570 埠等 PC 打招呼，之後把狀態送回打招呼的那個位址。
#pragma once

#include <cstddef>
#include <cstdint>
#include <cstring>

namespace qgl {

constexpr uint16_t kPort = 28570;
constexpr char kMagic[4] = {'Q', 'G', 'L', '1'};
constexpr uint8_t kVersion = 1;

// 封包種類
constexpr uint8_t kHello = 1;      // PC → 頭顯：我在這裡，請把狀態送給我。每 0.5 秒一次，停 3 秒頭顯就不再送
constexpr uint8_t kHaptic = 2;     // PC → 頭顯：讓某一支手把震動
constexpr uint8_t kState = 0x10;   // 頭顯 → PC：兩支手把的姿態和按鍵

// State.flags
constexpr uint16_t kSessionRunning = 1 << 0;   // OpenXR 工作階段在跑（頭顯醒著、程式沒被關掉）
constexpr uint16_t kSessionFocused = 1 << 1;   // 程式在前景，手把輸入有效
constexpr uint16_t kHmdValid = 1 << 2;         // hmdPose 有效
constexpr uint16_t kTimeIsNow = 1 << 3;        // 姿態取樣在「現在＋PC 要求的預測量」；沒有這個旗標表示用的是預測的顯示時間

// HandState.flags
constexpr uint16_t kHandActive = 1 << 0;           // 手把已連上
constexpr uint16_t kPositionValid = 1 << 1;
constexpr uint16_t kOrientationValid = 1 << 2;
constexpr uint16_t kPositionTracked = 1 << 3;      // 位置是真的追蹤到的，不是推估的
constexpr uint16_t kOrientationTracked = 1 << 4;

// HandState.buttons
constexpr uint16_t kButtonPrimary = 1 << 0;     // 右手 A、左手 X
constexpr uint16_t kButtonSecondary = 1 << 1;   // 右手 B、左手 Y
constexpr uint16_t kButtonStick = 1 << 2;       // 按下搖桿
constexpr uint16_t kButtonMenu = 1 << 3;        // 左手的選單鍵

struct HandState {
    uint16_t flags = 0;
    uint16_t buttons = 0;
    float trigger = 0, squeeze = 0, stickX = 0, stickY = 0;
    float pose[7] = {0, 0, 0, 0, 0, 0, 1};   // 相對於頭顯：位置 xyz（公尺）、方向四元數 xyzw
};

struct State {
    uint16_t flags = 0;
    uint32_t seq = 0;
    int64_t timeNs = 0;                          // 頭顯的單調時鐘
    float hmdPose[7] = {0, 0, 0, 0, 0, 0, 1};    // 頭顯在自己的追蹤空間裡的姿態（只用來診斷頭顯有沒有被移動）
    float hmdLinearSpeed = 0, hmdAngularSpeed = 0;   // 公尺／秒、弧度／秒
    float displayHz = 0;
    HandState hands[2];                          // 0 左手、1 右手
};

struct Hello {
    uint16_t rateHz = 0;       // 希望的更新率，0 表示不指定
    float predictSec = 0;      // 姿態往後預測多少秒
};

struct Haptic {
    uint8_t hand = 0;          // 0 左手、1 右手
    uint16_t durationMs = 0;
    float amplitude = 0;       // 0 到 1
    float frequency = 0;       // 0 表示用預設值
};

constexpr size_t kHeaderSize = 4 + 1 + 1 + 2;
constexpr size_t kStateSize = kHeaderSize + 4 + 8 + 7 * 4 + 2 * 4 + 4 + 2 * (2 + 2 + 4 * 4 + 7 * 4);   // 156
constexpr size_t kHelloSize = kHeaderSize + 4;      // 12
constexpr size_t kHapticSize = kHeaderSize + 8;     // 16

namespace detail {
template <class T>
inline void put(uint8_t*& p, T v) {
    std::memcpy(p, &v, sizeof v);
    p += sizeof v;
}
template <class T>
inline T get(const uint8_t*& p) {
    T v;
    std::memcpy(&v, p, sizeof v);
    p += sizeof v;
    return v;
}
}   // namespace detail

// 寫進 out（至少 kStateSize 位元組），回傳寫了幾個位元組。
inline size_t packState(const State& s, uint8_t* out) {
    using detail::put;
    uint8_t* p = out;
    std::memcpy(p, kMagic, 4);
    p += 4;
    put<uint8_t>(p, kState);
    put<uint8_t>(p, kVersion);
    put<uint16_t>(p, s.flags);
    put<uint32_t>(p, s.seq);
    put<int64_t>(p, s.timeNs);
    for (float f : s.hmdPose) put<float>(p, f);
    put<float>(p, s.hmdLinearSpeed);
    put<float>(p, s.hmdAngularSpeed);
    put<float>(p, s.displayHz);
    for (const HandState& h : s.hands) {
        put<uint16_t>(p, h.flags);
        put<uint16_t>(p, h.buttons);
        put<float>(p, h.trigger);
        put<float>(p, h.squeeze);
        put<float>(p, h.stickX);
        put<float>(p, h.stickY);
        for (float f : h.pose) put<float>(p, f);
    }
    return static_cast<size_t>(p - out);
}

// 檢查開頭的識別碼，回傳封包種類；不是這個協定的封包回傳 0。
inline uint8_t packetType(const uint8_t* data, size_t size) {
    if (size < kHeaderSize || std::memcmp(data, kMagic, 4) != 0) return 0;
    return data[4];
}

inline bool parseHello(const uint8_t* data, size_t size, Hello* out) {
    if (size < kHelloSize || packetType(data, size) != kHello || data[5] != kVersion) return false;
    const uint8_t* p = data + 6;
    out->rateHz = detail::get<uint16_t>(p);
    out->predictSec = detail::get<float>(p);
    return true;
}

inline bool parseHaptic(const uint8_t* data, size_t size, Haptic* out) {
    if (size < kHapticSize || packetType(data, size) != kHaptic) return false;
    const uint8_t* p = data + 5;
    out->hand = detail::get<uint8_t>(p);
    out->durationMs = detail::get<uint16_t>(p);
    out->amplitude = detail::get<float>(p);
    out->frequency = detail::get<float>(p);
    return true;
}

}   // namespace qgl
