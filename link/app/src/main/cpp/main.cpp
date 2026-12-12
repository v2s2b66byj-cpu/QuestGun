// QuestGun Link — 頭顯端的小程式。
//
// 只做一件事：每一幀讀兩支手把「相對於頭顯」的姿態和按鍵，用 UDP 送給 PC 上的 questgun.py。
// 不解碼影像、不畫任何東西（每一幀送出零個圖層，頭顯裡是黑畫面），所以 PC 不需要 SteamVR 和串流程式。
//
// 流程：PC 每 0.5 秒送一個「打招呼」封包到本機的 UDP 28570 埠；這裡就把狀態送回那個位址。
// PC 停止打招呼 3 秒後停止傳送。PC 也可以送「震動」封包。封包格式見 protocol.h。

#include <jni.h>

#include <EGL/egl.h>
#include <android/log.h>
#include <android_native_app_glue.h>

#include <arpa/inet.h>
#include <fcntl.h>
#include <ifaddrs.h>
#include <netinet/in.h>
#include <sys/socket.h>
#include <time.h>
#include <unistd.h>

#include <cerrno>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <string>
#include <vector>

#define XR_USE_PLATFORM_ANDROID
#define XR_USE_GRAPHICS_API_OPENGL_ES
#define XR_USE_TIMESPEC
#include <openxr/openxr.h>
#include <openxr/openxr_platform.h>

#include "protocol.h"

#ifndef EGL_OPENGL_ES3_BIT
#define EGL_OPENGL_ES3_BIT 0x00000040
#endif

namespace {

const char* const kTag = "QuestGunLink";
#define LOGI(...) __android_log_print(ANDROID_LOG_INFO, kTag, __VA_ARGS__)
#define LOGW(...) __android_log_print(ANDROID_LOG_WARN, kTag, __VA_ARGS__)
#define LOGE(...) __android_log_print(ANDROID_LOG_ERROR, kTag, __VA_ARGS__)

constexpr int64_t kPeerTimeoutNs = 3000000000LL;   // PC 這麼久沒打招呼就停止傳送
constexpr float kMaxPredictSec = 0.1f;

struct Link {
    android_app* app = nullptr;
    bool resumed = false;

    // EGL：OpenXR 建立工作階段時要求一個繪圖環境，實際上不會用它畫任何東西
    EGLDisplay display = EGL_NO_DISPLAY;
    EGLConfig config = nullptr;
    EGLContext context = EGL_NO_CONTEXT;
    EGLSurface surface = EGL_NO_SURFACE;

    // OpenXR
    XrInstance instance = XR_NULL_HANDLE;
    XrSystemId systemId = XR_NULL_SYSTEM_ID;
    XrSession session = XR_NULL_HANDLE;
    XrSessionState state = XR_SESSION_STATE_UNKNOWN;
    bool running = false;
    bool finishing = false;
    XrSpace viewSpace = XR_NULL_HANDLE;
    XrSpace localSpace = XR_NULL_HANDLE;
    XrSpace aimSpace[2] = {XR_NULL_HANDLE, XR_NULL_HANDLE};
    XrPath handPath[2] = {XR_NULL_PATH, XR_NULL_PATH};
    XrActionSet actionSet = XR_NULL_HANDLE;
    XrAction aim = XR_NULL_HANDLE, trigger = XR_NULL_HANDLE, squeeze = XR_NULL_HANDLE, stick = XR_NULL_HANDLE;
    XrAction stickClick = XR_NULL_HANDLE, primary = XR_NULL_HANDLE, secondary = XR_NULL_HANDLE, menu = XR_NULL_HANDLE;
    XrAction haptic = XR_NULL_HANDLE;

    // 選用的擴充功能
    PFN_xrConvertTimespecTimeToTimeKHR convertTime = nullptr;
    PFN_xrEnumerateDisplayRefreshRatesFB enumerateRates = nullptr;
    PFN_xrRequestDisplayRefreshRateFB requestRate = nullptr;
    PFN_xrPerfSettingsSetPerformanceLevelEXT setPerfLevel = nullptr;

    // 網路
    int sock = -1;
    sockaddr_in peer{};
    bool hasPeer = false;
    int64_t peerSeenNs = 0;
    float predictSec = 0;
    uint16_t wantRateHz = 0, appliedRateHz = 0;
    uint32_t seq = 0;
    float displayHz = 0;
    int64_t lastIdleSendNs = 0;
    int consecutiveFrameErrors = 0;
};

int64_t nowNs() {
    timespec ts{};
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return static_cast<int64_t>(ts.tv_sec) * 1000000000LL + ts.tv_nsec;
}

bool ok(XrResult result, const char* what) {
    if (XR_FAILED(result)) {
        LOGE("%s failed: XrResult %d", what, static_cast<int>(result));
        return false;
    }
    return true;
}

// ───────────────────────── EGL ─────────────────────────

bool initEgl(Link& l) {
    l.display = eglGetDisplay(EGL_DEFAULT_DISPLAY);
    if (l.display == EGL_NO_DISPLAY || !eglInitialize(l.display, nullptr, nullptr)) {
        LOGE("eglInitialize failed: 0x%x", eglGetError());
        return false;
    }
    const EGLint configAttribs[] = {EGL_RENDERABLE_TYPE, EGL_OPENGL_ES3_BIT,
                                    EGL_SURFACE_TYPE,    EGL_PBUFFER_BIT,
                                    EGL_RED_SIZE,        8,
                                    EGL_GREEN_SIZE,      8,
                                    EGL_BLUE_SIZE,       8,
                                    EGL_ALPHA_SIZE,      8,
                                    EGL_NONE};
    EGLint count = 0;
    if (!eglChooseConfig(l.display, configAttribs, &l.config, 1, &count) || count < 1) {
        LOGE("eglChooseConfig failed: 0x%x", eglGetError());
        return false;
    }
    const EGLint contextAttribs[] = {EGL_CONTEXT_CLIENT_VERSION, 3, EGL_NONE};
    l.context = eglCreateContext(l.display, l.config, EGL_NO_CONTEXT, contextAttribs);
    if (l.context == EGL_NO_CONTEXT) {
        LOGE("eglCreateContext failed: 0x%x", eglGetError());
        return false;
    }
    const EGLint surfaceAttribs[] = {EGL_WIDTH, 16, EGL_HEIGHT, 16, EGL_NONE};
    l.surface = eglCreatePbufferSurface(l.display, l.config, surfaceAttribs);
    if (l.surface == EGL_NO_SURFACE || !eglMakeCurrent(l.display, l.surface, l.surface, l.context)) {
        LOGE("EGL surface setup failed: 0x%x", eglGetError());
        return false;
    }
    return true;
}

void shutdownEgl(Link& l) {
    if (l.display == EGL_NO_DISPLAY) return;
    eglMakeCurrent(l.display, EGL_NO_SURFACE, EGL_NO_SURFACE, EGL_NO_CONTEXT);
    if (l.surface != EGL_NO_SURFACE) eglDestroySurface(l.display, l.surface);
    if (l.context != EGL_NO_CONTEXT) eglDestroyContext(l.display, l.context);
    eglTerminate(l.display);
    l.display = EGL_NO_DISPLAY;
}

// ───────────────────────── OpenXR：建立 ─────────────────────────

template <class Fn>
void loadFunction(XrInstance instance, const char* name, Fn* out) {
    PFN_xrVoidFunction fn = nullptr;
    if (XR_SUCCEEDED(xrGetInstanceProcAddr(instance, name, &fn))) {
        *out = reinterpret_cast<Fn>(fn);
    } else {
        *out = nullptr;
    }
}

bool initXr(Link& l) {
    android_app* app = l.app;

    // Android 上要先把 Java 虛擬機和 Activity 交給載入器，其他 OpenXR 函式才能用
    PFN_xrInitializeLoaderKHR initializeLoader = nullptr;
    loadFunction(XR_NULL_HANDLE, "xrInitializeLoaderKHR", &initializeLoader);
    if (initializeLoader == nullptr) {
        LOGE("xrInitializeLoaderKHR is not available");
        return false;
    }
    XrLoaderInitInfoAndroidKHR loaderInfo{XR_TYPE_LOADER_INIT_INFO_ANDROID_KHR};
    loaderInfo.applicationVM = app->activity->vm;
    loaderInfo.applicationContext = app->activity->clazz;
    if (!ok(initializeLoader(reinterpret_cast<const XrLoaderInitInfoBaseHeaderKHR*>(&loaderInfo)), "xrInitializeLoaderKHR")) {
        return false;
    }

    // 看執行環境支援哪些擴充功能
    uint32_t extCount = 0;
    xrEnumerateInstanceExtensionProperties(nullptr, 0, &extCount, nullptr);
    std::vector<XrExtensionProperties> available(extCount, XrExtensionProperties{XR_TYPE_EXTENSION_PROPERTIES});
    if (extCount > 0) {
        xrEnumerateInstanceExtensionProperties(nullptr, extCount, &extCount, available.data());
    }
    auto has = [&](const char* name) {
        for (const XrExtensionProperties& e : available) {
            if (std::strcmp(e.extensionName, name) == 0) return true;
        }
        return false;
    };
    std::vector<const char*> extensions = {XR_KHR_ANDROID_CREATE_INSTANCE_EXTENSION_NAME,
                                           XR_KHR_OPENGL_ES_ENABLE_EXTENSION_NAME};
    const bool hasTime = has(XR_KHR_CONVERT_TIMESPEC_TIME_EXTENSION_NAME);
    const bool hasRate = has(XR_FB_DISPLAY_REFRESH_RATE_EXTENSION_NAME);
    const bool hasPerf = has(XR_EXT_PERFORMANCE_SETTINGS_EXTENSION_NAME);
    if (hasTime) extensions.push_back(XR_KHR_CONVERT_TIMESPEC_TIME_EXTENSION_NAME);
    if (hasRate) extensions.push_back(XR_FB_DISPLAY_REFRESH_RATE_EXTENSION_NAME);
    if (hasPerf) extensions.push_back(XR_EXT_PERFORMANCE_SETTINGS_EXTENSION_NAME);

    XrInstanceCreateInfoAndroidKHR androidInfo{XR_TYPE_INSTANCE_CREATE_INFO_ANDROID_KHR};
    androidInfo.applicationVM = app->activity->vm;
    androidInfo.applicationActivity = app->activity->clazz;

    XrInstanceCreateInfo createInfo{XR_TYPE_INSTANCE_CREATE_INFO};
    createInfo.next = &androidInfo;
    std::strncpy(createInfo.applicationInfo.applicationName, "QuestGun Link", XR_MAX_APPLICATION_NAME_SIZE - 1);
    createInfo.applicationInfo.applicationVersion = 1;
    createInfo.applicationInfo.apiVersion = XR_MAKE_VERSION(1, 0, 0);
    createInfo.enabledExtensionCount = static_cast<uint32_t>(extensions.size());
    createInfo.enabledExtensionNames = extensions.data();
    if (!ok(xrCreateInstance(&createInfo, &l.instance), "xrCreateInstance")) return false;

    if (hasTime) loadFunction(l.instance, "xrConvertTimespecTimeToTimeKHR", &l.convertTime);
    if (hasRate) {
        loadFunction(l.instance, "xrEnumerateDisplayRefreshRatesFB", &l.enumerateRates);
        loadFunction(l.instance, "xrRequestDisplayRefreshRateFB", &l.requestRate);
    }
    if (hasPerf) loadFunction(l.instance, "xrPerfSettingsSetPerformanceLevelEXT", &l.setPerfLevel);
    LOGI("OpenXR instance created (time conversion %d, refresh rate %d, performance settings %d)",
         l.convertTime != nullptr, l.requestRate != nullptr, l.setPerfLevel != nullptr);

    XrSystemGetInfo systemInfo{XR_TYPE_SYSTEM_GET_INFO};
    systemInfo.formFactor = XR_FORM_FACTOR_HEAD_MOUNTED_DISPLAY;
    if (!ok(xrGetSystem(l.instance, &systemInfo, &l.systemId), "xrGetSystem")) return false;

    // 規格要求建立工作階段前先問過繪圖需求
    PFN_xrGetOpenGLESGraphicsRequirementsKHR getRequirements = nullptr;
    loadFunction(l.instance, "xrGetOpenGLESGraphicsRequirementsKHR", &getRequirements);
    if (getRequirements == nullptr) {
        LOGE("xrGetOpenGLESGraphicsRequirementsKHR is not available");
        return false;
    }
    XrGraphicsRequirementsOpenGLESKHR requirements{XR_TYPE_GRAPHICS_REQUIREMENTS_OPENGL_ES_KHR};
    if (!ok(getRequirements(l.instance, l.systemId, &requirements), "xrGetOpenGLESGraphicsRequirementsKHR")) return false;

    XrGraphicsBindingOpenGLESAndroidKHR binding{XR_TYPE_GRAPHICS_BINDING_OPENGL_ES_ANDROID_KHR};
    binding.display = l.display;
    binding.config = l.config;
    binding.context = l.context;
    XrSessionCreateInfo sessionInfo{XR_TYPE_SESSION_CREATE_INFO};
    sessionInfo.next = &binding;
    sessionInfo.systemId = l.systemId;
    if (!ok(xrCreateSession(l.instance, &sessionInfo, &l.session), "xrCreateSession")) return false;

    XrReferenceSpaceCreateInfo spaceInfo{XR_TYPE_REFERENCE_SPACE_CREATE_INFO};
    spaceInfo.poseInReferenceSpace.orientation.w = 1.0f;
    spaceInfo.referenceSpaceType = XR_REFERENCE_SPACE_TYPE_VIEW;
    if (!ok(xrCreateReferenceSpace(l.session, &spaceInfo, &l.viewSpace), "xrCreateReferenceSpace(VIEW)")) return false;
    spaceInfo.referenceSpaceType = XR_REFERENCE_SPACE_TYPE_LOCAL;
    if (!ok(xrCreateReferenceSpace(l.session, &spaceInfo, &l.localSpace), "xrCreateReferenceSpace(LOCAL)")) return false;
    return true;
}

XrPath toPath(const Link& l, const char* text) {
    XrPath path = XR_NULL_PATH;
    ok(xrStringToPath(l.instance, text, &path), text);
    return path;
}

bool makeAction(Link& l, XrActionType type, const char* name, const char* label, XrAction* out) {
    XrActionCreateInfo info{XR_TYPE_ACTION_CREATE_INFO};
    info.actionType = type;
    std::strncpy(info.actionName, name, XR_MAX_ACTION_NAME_SIZE - 1);
    std::strncpy(info.localizedActionName, label, XR_MAX_LOCALIZED_ACTION_NAME_SIZE - 1);
    info.countSubactionPaths = 2;
    info.subactionPaths = l.handPath;
    return ok(xrCreateAction(l.actionSet, &info, out), name);
}

bool initActions(Link& l) {
    l.handPath[0] = toPath(l, "/user/hand/left");
    l.handPath[1] = toPath(l, "/user/hand/right");

    XrActionSetCreateInfo setInfo{XR_TYPE_ACTION_SET_CREATE_INFO};
    std::strncpy(setInfo.actionSetName, "gun", XR_MAX_ACTION_SET_NAME_SIZE - 1);
    std::strncpy(setInfo.localizedActionSetName, "Light gun", XR_MAX_LOCALIZED_ACTION_SET_NAME_SIZE - 1);
    if (!ok(xrCreateActionSet(l.instance, &setInfo, &l.actionSet), "xrCreateActionSet")) return false;

    if (!makeAction(l, XR_ACTION_TYPE_POSE_INPUT, "aim", "Aim pose", &l.aim) ||
        !makeAction(l, XR_ACTION_TYPE_FLOAT_INPUT, "trigger", "Trigger", &l.trigger) ||
        !makeAction(l, XR_ACTION_TYPE_FLOAT_INPUT, "squeeze", "Grip", &l.squeeze) ||
        !makeAction(l, XR_ACTION_TYPE_VECTOR2F_INPUT, "stick", "Thumbstick", &l.stick) ||
        !makeAction(l, XR_ACTION_TYPE_BOOLEAN_INPUT, "stick_click", "Thumbstick click", &l.stickClick) ||
        !makeAction(l, XR_ACTION_TYPE_BOOLEAN_INPUT, "primary", "A or X", &l.primary) ||
        !makeAction(l, XR_ACTION_TYPE_BOOLEAN_INPUT, "secondary", "B or Y", &l.secondary) ||
        !makeAction(l, XR_ACTION_TYPE_BOOLEAN_INPUT, "menu", "Menu", &l.menu) ||
        !makeAction(l, XR_ACTION_TYPE_VIBRATION_OUTPUT, "haptic", "Vibration", &l.haptic)) {
        return false;
    }

    // Touch Pro 在沒有另外要求 Pro 專用對應時，執行環境會把它當成一般的 Touch 手把來對應
    const std::vector<XrActionSuggestedBinding> bindings = {
        {l.aim, toPath(l, "/user/hand/left/input/aim/pose")},
        {l.aim, toPath(l, "/user/hand/right/input/aim/pose")},
        {l.trigger, toPath(l, "/user/hand/left/input/trigger/value")},
        {l.trigger, toPath(l, "/user/hand/right/input/trigger/value")},
        {l.squeeze, toPath(l, "/user/hand/left/input/squeeze/value")},
        {l.squeeze, toPath(l, "/user/hand/right/input/squeeze/value")},
        {l.stick, toPath(l, "/user/hand/left/input/thumbstick")},
        {l.stick, toPath(l, "/user/hand/right/input/thumbstick")},
        {l.stickClick, toPath(l, "/user/hand/left/input/thumbstick/click")},
        {l.stickClick, toPath(l, "/user/hand/right/input/thumbstick/click")},
        {l.primary, toPath(l, "/user/hand/left/input/x/click")},
        {l.primary, toPath(l, "/user/hand/right/input/a/click")},
        {l.secondary, toPath(l, "/user/hand/left/input/y/click")},
        {l.secondary, toPath(l, "/user/hand/right/input/b/click")},
        {l.menu, toPath(l, "/user/hand/left/input/menu/click")},
        {l.haptic, toPath(l, "/user/hand/left/output/haptic")},
        {l.haptic, toPath(l, "/user/hand/right/output/haptic")},
    };
    XrInteractionProfileSuggestedBinding suggested{XR_TYPE_INTERACTION_PROFILE_SUGGESTED_BINDING};
    suggested.interactionProfile = toPath(l, "/interaction_profiles/oculus/touch_controller");
    suggested.countSuggestedBindings = static_cast<uint32_t>(bindings.size());
    suggested.suggestedBindings = bindings.data();
    if (!ok(xrSuggestInteractionProfileBindings(l.instance, &suggested), "xrSuggestInteractionProfileBindings")) return false;

    for (int hand = 0; hand < 2; ++hand) {
        XrActionSpaceCreateInfo spaceInfo{XR_TYPE_ACTION_SPACE_CREATE_INFO};
        spaceInfo.action = l.aim;
        spaceInfo.subactionPath = l.handPath[hand];
        spaceInfo.poseInActionSpace.orientation.w = 1.0f;
        if (!ok(xrCreateActionSpace(l.session, &spaceInfo, &l.aimSpace[hand]), "xrCreateActionSpace")) return false;
    }

    XrSessionActionSetsAttachInfo attachInfo{XR_TYPE_SESSION_ACTION_SETS_ATTACH_INFO};
    attachInfo.countActionSets = 1;
    attachInfo.actionSets = &l.actionSet;
    return ok(xrAttachSessionActionSets(l.session, &attachInfo), "xrAttachSessionActionSets");
}

void shutdownXr(Link& l) {
    if (l.session != XR_NULL_HANDLE) xrDestroySession(l.session);   // 連同底下的空間一起銷毀
    if (l.instance != XR_NULL_HANDLE) xrDestroyInstance(l.instance);   // 連同動作組一起銷毀
    l.session = XR_NULL_HANDLE;
    l.instance = XR_NULL_HANDLE;
}

// ───────────────────────── 網路 ─────────────────────────

void logAddresses() {
    ifaddrs* list = nullptr;
    if (getifaddrs(&list) != 0) return;
    for (ifaddrs* it = list; it != nullptr; it = it->ifa_next) {
        if (it->ifa_addr == nullptr || it->ifa_addr->sa_family != AF_INET) continue;
        const sockaddr_in* addr = reinterpret_cast<const sockaddr_in*>(it->ifa_addr);
        if (ntohl(addr->sin_addr.s_addr) >> 24 == 127) continue;
        char text[INET_ADDRSTRLEN] = {};
        inet_ntop(AF_INET, &addr->sin_addr, text, sizeof text);
        LOGI("Listening on %s:%d (%s)", text, qgl::kPort, it->ifa_name);
    }
    freeifaddrs(list);
}

bool openSocket(Link& l) {
    l.sock = socket(AF_INET, SOCK_DGRAM, 0);
    if (l.sock < 0) {
        LOGE("socket() failed: %s", strerror(errno));
        return false;
    }
    int yes = 1;
    setsockopt(l.sock, SOL_SOCKET, SO_REUSEADDR, &yes, sizeof yes);
    sockaddr_in addr{};
    addr.sin_family = AF_INET;
    addr.sin_addr.s_addr = htonl(INADDR_ANY);
    addr.sin_port = htons(qgl::kPort);
    if (bind(l.sock, reinterpret_cast<const sockaddr*>(&addr), sizeof addr) != 0) {
        LOGE("bind() to UDP port %d failed: %s", qgl::kPort, strerror(errno));
        close(l.sock);
        l.sock = -1;
        return false;
    }
    fcntl(l.sock, F_SETFL, fcntl(l.sock, F_GETFL, 0) | O_NONBLOCK);
    logAddresses();
    return true;
}

void applyHaptic(Link& l, const qgl::Haptic& h) {
    if (!l.running || l.session == XR_NULL_HANDLE || h.hand > 1) return;
    XrHapticVibration vibration{XR_TYPE_HAPTIC_VIBRATION};
    vibration.amplitude = std::fmin(std::fmax(h.amplitude, 0.0f), 1.0f);
    vibration.duration = h.durationMs > 0 ? static_cast<XrDuration>(h.durationMs) * 1000000 : XR_MIN_HAPTIC_DURATION;
    vibration.frequency = h.frequency > 0 ? h.frequency : XR_FREQUENCY_UNSPECIFIED;
    XrHapticActionInfo info{XR_TYPE_HAPTIC_ACTION_INFO};
    info.action = l.haptic;
    info.subactionPath = l.handPath[h.hand];
    xrApplyHapticFeedback(l.session, &info, reinterpret_cast<const XrHapticBaseHeader*>(&vibration));
}

// 收 PC 送來的封包。每一輪最多處理 32 個，不會卡住主迴圈。
void pollSocket(Link& l) {
    if (l.sock < 0) return;
    for (int i = 0; i < 32; ++i) {
        uint8_t buffer[64];
        sockaddr_in from{};
        socklen_t fromSize = sizeof from;
        const ssize_t size = recvfrom(l.sock, buffer, sizeof buffer, 0, reinterpret_cast<sockaddr*>(&from), &fromSize);
        if (size <= 0) break;
        const uint8_t type = qgl::packetType(buffer, static_cast<size_t>(size));
        if (type == qgl::kHello) {
            qgl::Hello hello;
            if (!qgl::parseHello(buffer, static_cast<size_t>(size), &hello)) continue;
            const bool changed = !l.hasPeer || from.sin_addr.s_addr != l.peer.sin_addr.s_addr || from.sin_port != l.peer.sin_port;
            l.peer = from;
            l.hasPeer = true;
            l.peerSeenNs = nowNs();
            l.predictSec = std::fmin(std::fmax(hello.predictSec, 0.0f), kMaxPredictSec);
            l.wantRateHz = hello.rateHz;
            if (changed) {
                char text[INET_ADDRSTRLEN] = {};
                inet_ntop(AF_INET, &from.sin_addr, text, sizeof text);
                LOGI("PC connected: %s:%d (rate %d Hz, predict %.0f ms)", text, ntohs(from.sin_port), hello.rateHz,
                     l.predictSec * 1000.0f);
            }
        } else if (type == qgl::kHaptic) {
            qgl::Haptic haptic;
            if (qgl::parseHaptic(buffer, static_cast<size_t>(size), &haptic)) applyHaptic(l, haptic);
        }
    }
    if (l.hasPeer && nowNs() - l.peerSeenNs > kPeerTimeoutNs) {
        l.hasPeer = false;
        LOGI("PC stopped asking for data");
    }
}

void sendState(Link& l, qgl::State& state) {
    if (l.sock < 0 || !l.hasPeer) return;
    state.seq = ++l.seq;
    state.timeNs = nowNs();
    state.displayHz = l.displayHz;
    uint8_t buffer[qgl::kStateSize];
    const size_t size = qgl::packState(state, buffer);
    sendto(l.sock, buffer, size, 0, reinterpret_cast<const sockaddr*>(&l.peer), sizeof l.peer);
}

// ───────────────────────── OpenXR：每一幀 ─────────────────────────

void copyPose(const XrPosef& pose, float out[7]) {
    out[0] = pose.position.x;
    out[1] = pose.position.y;
    out[2] = pose.position.z;
    out[3] = pose.orientation.x;
    out[4] = pose.orientation.y;
    out[5] = pose.orientation.z;
    out[6] = pose.orientation.w;
}

float length(const XrVector3f& v) { return std::sqrt(v.x * v.x + v.y * v.y + v.z * v.z); }

bool readBool(Link& l, XrAction action, int hand) {
    XrActionStateGetInfo info{XR_TYPE_ACTION_STATE_GET_INFO};
    info.action = action;
    info.subactionPath = l.handPath[hand];
    XrActionStateBoolean value{XR_TYPE_ACTION_STATE_BOOLEAN};
    return XR_SUCCEEDED(xrGetActionStateBoolean(l.session, &info, &value)) && value.isActive && value.currentState;
}

float readFloat(Link& l, XrAction action, int hand) {
    XrActionStateGetInfo info{XR_TYPE_ACTION_STATE_GET_INFO};
    info.action = action;
    info.subactionPath = l.handPath[hand];
    XrActionStateFloat value{XR_TYPE_ACTION_STATE_FLOAT};
    if (XR_SUCCEEDED(xrGetActionStateFloat(l.session, &info, &value)) && value.isActive) return value.currentState;
    return 0.0f;
}

void applyRefreshRate(Link& l) {
    if (l.wantRateHz == l.appliedRateHz) return;
    l.appliedRateHz = l.wantRateHz;
    if (l.wantRateHz == 0 || l.enumerateRates == nullptr || l.requestRate == nullptr) return;
    uint32_t count = 0;
    if (XR_FAILED(l.enumerateRates(l.session, 0, &count, nullptr)) || count == 0) return;
    std::vector<float> rates(count);
    if (XR_FAILED(l.enumerateRates(l.session, count, &count, rates.data()))) return;
    float best = rates[0];
    for (uint32_t i = 0; i < count; ++i) {   // 選最接近 PC 要求的那一個
        if (std::fabs(rates[i] - l.wantRateHz) < std::fabs(best - l.wantRateHz)) best = rates[i];
    }
    const XrResult result = l.requestRate(l.session, best);
    LOGI("Requested display refresh rate %.0f Hz (asked for %d): XrResult %d", best, l.wantRateHz, static_cast<int>(result));
}

void sampleAndSend(Link& l, XrTime displayTime) {
    qgl::State state;
    state.flags = qgl::kSessionRunning;
    if (l.state == XR_SESSION_STATE_FOCUSED) state.flags |= qgl::kSessionFocused;

    // 取樣時間：能換算時鐘就用「現在＋PC 要求的預測量」，否則用系統預測的顯示時間
    XrTime sampleTime = displayTime;
    if (l.convertTime != nullptr) {
        timespec ts{};
        clock_gettime(CLOCK_MONOTONIC, &ts);
        XrTime now = 0;
        if (XR_SUCCEEDED(l.convertTime(l.instance, &ts, &now))) {
            sampleTime = now + static_cast<XrTime>(l.predictSec * 1e9f);
            state.flags |= qgl::kTimeIsNow;
        }
    }

    XrActiveActionSet active{l.actionSet, XR_NULL_PATH};
    XrActionsSyncInfo syncInfo{XR_TYPE_ACTIONS_SYNC_INFO};
    syncInfo.countActiveActionSets = 1;
    syncInfo.activeActionSets = &active;
    xrSyncActions(l.session, &syncInfo);   // 不在前景時會回報 XR_SESSION_NOT_FOCUSED，此時各個動作都是「未啟用」

    XrSpaceVelocity velocity{XR_TYPE_SPACE_VELOCITY};
    XrSpaceLocation hmd{XR_TYPE_SPACE_LOCATION};
    hmd.next = &velocity;
    if (XR_SUCCEEDED(xrLocateSpace(l.viewSpace, l.localSpace, sampleTime, &hmd)) &&
        (hmd.locationFlags & XR_SPACE_LOCATION_POSITION_VALID_BIT) != 0 &&
        (hmd.locationFlags & XR_SPACE_LOCATION_ORIENTATION_VALID_BIT) != 0) {
        state.flags |= qgl::kHmdValid;
        copyPose(hmd.pose, state.hmdPose);
        if ((velocity.velocityFlags & XR_SPACE_VELOCITY_LINEAR_VALID_BIT) != 0) state.hmdLinearSpeed = length(velocity.linearVelocity);
        if ((velocity.velocityFlags & XR_SPACE_VELOCITY_ANGULAR_VALID_BIT) != 0) state.hmdAngularSpeed = length(velocity.angularVelocity);
    }

    for (int hand = 0; hand < 2; ++hand) {
        qgl::HandState& out = state.hands[hand];
        XrActionStateGetInfo info{XR_TYPE_ACTION_STATE_GET_INFO};
        info.action = l.aim;
        info.subactionPath = l.handPath[hand];
        XrActionStatePose poseState{XR_TYPE_ACTION_STATE_POSE};
        if (XR_FAILED(xrGetActionStatePose(l.session, &info, &poseState)) || !poseState.isActive) continue;
        out.flags |= qgl::kHandActive;

        // 直接問「手把相對於頭顯」的姿態。頭顯重設追蹤原點時兩者一起變，相對關係不受影響
        XrSpaceLocation location{XR_TYPE_SPACE_LOCATION};
        if (XR_SUCCEEDED(xrLocateSpace(l.aimSpace[hand], l.viewSpace, sampleTime, &location))) {
            if ((location.locationFlags & XR_SPACE_LOCATION_POSITION_VALID_BIT) != 0) out.flags |= qgl::kPositionValid;
            if ((location.locationFlags & XR_SPACE_LOCATION_ORIENTATION_VALID_BIT) != 0) out.flags |= qgl::kOrientationValid;
            if ((location.locationFlags & XR_SPACE_LOCATION_POSITION_TRACKED_BIT) != 0) out.flags |= qgl::kPositionTracked;
            if ((location.locationFlags & XR_SPACE_LOCATION_ORIENTATION_TRACKED_BIT) != 0) out.flags |= qgl::kOrientationTracked;
            if ((out.flags & qgl::kPositionValid) != 0 && (out.flags & qgl::kOrientationValid) != 0) {
                copyPose(location.pose, out.pose);
            }
        }

        out.trigger = readFloat(l, l.trigger, hand);
        out.squeeze = readFloat(l, l.squeeze, hand);
        XrActionStateVector2f stickState{XR_TYPE_ACTION_STATE_VECTOR2F};
        info.action = l.stick;
        if (XR_SUCCEEDED(xrGetActionStateVector2f(l.session, &info, &stickState)) && stickState.isActive) {
            out.stickX = stickState.currentState.x;
            out.stickY = stickState.currentState.y;
        }
        if (readBool(l, l.primary, hand)) out.buttons |= qgl::kButtonPrimary;
        if (readBool(l, l.secondary, hand)) out.buttons |= qgl::kButtonSecondary;
        if (readBool(l, l.stickClick, hand)) out.buttons |= qgl::kButtonStick;
        if (readBool(l, l.menu, hand)) out.buttons |= qgl::kButtonMenu;
    }

    sendState(l, state);
}

void runFrame(Link& l) {
    XrFrameWaitInfo waitInfo{XR_TYPE_FRAME_WAIT_INFO};
    XrFrameState frameState{XR_TYPE_FRAME_STATE};
    if (XR_FAILED(xrWaitFrame(l.session, &waitInfo, &frameState))) {   // 正常情況下這裡會等到下一幀，節奏由頭顯的更新率決定
        if (++l.consecutiveFrameErrors == 1) LOGW("xrWaitFrame failed");
        usleep(10000);
        return;
    }
    l.consecutiveFrameErrors = 0;
    XrFrameBeginInfo beginInfo{XR_TYPE_FRAME_BEGIN_INFO};
    const XrResult began = xrBeginFrame(l.session, &beginInfo);
    if (frameState.predictedDisplayPeriod > 0) l.displayHz = 1e9f / static_cast<float>(frameState.predictedDisplayPeriod);

    applyRefreshRate(l);
    sampleAndSend(l, frameState.predictedDisplayTime);

    if (XR_FAILED(began)) return;
    XrFrameEndInfo endInfo{XR_TYPE_FRAME_END_INFO};   // 零個圖層：頭顯裡是黑畫面，顯示晶片幾乎沒有負擔
    endInfo.displayTime = frameState.predictedDisplayTime;
    endInfo.environmentBlendMode = XR_ENVIRONMENT_BLEND_MODE_OPAQUE;
    endInfo.layerCount = 0;
    endInfo.layers = nullptr;
    xrEndFrame(l.session, &endInfo);
}

void onSessionState(Link& l, XrSessionState state) {
    LOGI("Session state %d -> %d", static_cast<int>(l.state), static_cast<int>(state));
    l.state = state;
    if (state == XR_SESSION_STATE_READY) {
        XrSessionBeginInfo beginInfo{XR_TYPE_SESSION_BEGIN_INFO};
        beginInfo.primaryViewConfigurationType = XR_VIEW_CONFIGURATION_TYPE_PRIMARY_STEREO;
        if (ok(xrBeginSession(l.session, &beginInfo), "xrBeginSession")) {
            l.running = true;
            l.appliedRateHz = 0;   // 重新開始後再要求一次更新率
            if (l.setPerfLevel != nullptr) {   // 這支程式幾乎不用運算，請系統用最省電的等級
                l.setPerfLevel(l.session, XR_PERF_SETTINGS_DOMAIN_CPU_EXT, XR_PERF_SETTINGS_LEVEL_POWER_SAVINGS_EXT);
                l.setPerfLevel(l.session, XR_PERF_SETTINGS_DOMAIN_GPU_EXT, XR_PERF_SETTINGS_LEVEL_POWER_SAVINGS_EXT);
            }
        }
    } else if (state == XR_SESSION_STATE_STOPPING) {
        l.running = false;
        ok(xrEndSession(l.session), "xrEndSession");
    } else if (state == XR_SESSION_STATE_EXITING || state == XR_SESSION_STATE_LOSS_PENDING) {
        l.running = false;
        l.finishing = true;
    }
}

void pollXrEvents(Link& l) {
    for (;;) {
        XrEventDataBuffer event{XR_TYPE_EVENT_DATA_BUFFER};
        if (xrPollEvent(l.instance, &event) != XR_SUCCESS) break;
        if (event.type == XR_TYPE_EVENT_DATA_SESSION_STATE_CHANGED) {
            const XrEventDataSessionStateChanged* changed = reinterpret_cast<const XrEventDataSessionStateChanged*>(&event);
            if (changed->session == l.session) onSessionState(l, changed->state);
        } else if (event.type == XR_TYPE_EVENT_DATA_INSTANCE_LOSS_PENDING) {
            l.running = false;
            l.finishing = true;
        }
    }
}

// ───────────────────────── Android ─────────────────────────

void onAppCommand(android_app* app, int32_t command) {
    Link* l = static_cast<Link*>(app->userData);
    if (command == APP_CMD_RESUME) l->resumed = true;
    if (command == APP_CMD_PAUSE) l->resumed = false;
}

}   // namespace

void android_main(android_app* app) {
    Link link;
    link.app = app;
    app->userData = &link;
    app->onAppCmd = onAppCommand;

    JNIEnv* env = nullptr;
    app->activity->vm->AttachCurrentThread(&env, nullptr);

    LOGI("QuestGun Link starting");
    const bool ready = initEgl(link) && initXr(link) && initActions(link);
    if (!ready) LOGE("Setup failed. The app stays open but sends no controller data; see the errors above.");
    openSocket(link);

    bool finishRequested = false;
    while (app->destroyRequested == 0) {
        // 處理 Android 的生命週期事件。工作階段在跑的時候不等待，節奏交給 xrWaitFrame
        for (;;) {
            int events = 0;
            android_poll_source* source = nullptr;
            const int timeoutMs = link.running ? 0 : 100;
            if (ALooper_pollOnce(timeoutMs, nullptr, &events, reinterpret_cast<void**>(&source)) < 0) break;
            if (source != nullptr) source->process(app, source);
            if (app->destroyRequested != 0) break;
        }
        if (app->destroyRequested != 0) break;

        pollSocket(link);
        if (ready) pollXrEvents(link);
        if (link.finishing) {
            if (!finishRequested) {
                finishRequested = true;
                ANativeActivity_finish(app->activity);
            }
            continue;
        }
        if (ready && link.running) {
            runFrame(link);
        } else if (nowNs() - link.lastIdleSendNs > 100000000LL) {
            // 工作階段沒在跑（頭顯待機、程式被切到背景）：每 0.1 秒回報一次，讓 PC 知道原因
            link.lastIdleSendNs = nowNs();
            qgl::State idle;
            sendState(link, idle);
        }
    }

    LOGI("QuestGun Link stopping");
    if (link.sock >= 0) close(link.sock);
    shutdownXr(link);
    shutdownEgl(link);
    app->activity->vm->DetachCurrentThread();
}
