# QuestGun

把 Meta Quest 的 Touch Pro 手把當成 PC 光槍：遊戲畫面留在電視上，手把指哪裡就打哪裡。

*Use Meta Quest Touch Pro controllers as a PC light gun. The game stays on your TV; the headset sits on a table as a fixed reference, and a small Python bridge turns where the controller points into an absolute mouse position. Includes a BepInEx plugin that gives The House of the Dead: Remake true point-and-shoot aiming. Documentation is in Traditional Chinese.*

Touch Pro 靠手把上的相機自我定位，所以頭顯不用戴，固定放在一旁當基準就好。程式讀手把相對於頭顯的姿態，算出槍口指向電視上的哪一點，再把滑鼠游標移過去。

## 分支

| 分支 | 內容 | 狀態 |
|---|---|---|
| `main` | 單人、雙人、頭顯直連都在這裡 | 死亡鬼屋 重製版 1P、2P 都實機可穩定遊玩；頭顯直連 2026-12-12 實機可玩 |
| `stable-1p-v1.0` | 2026-12-10 存檔的單人穩定版，只留作還原點，不再更新 | 只有 1P |
| `2p` | 雙人版當初的開發分支 | 2026-12-11 已併入 `main` |
| `direct-apk` | 頭顯直連和螢幕自動偵測的開發分支 | 2026-12-12 已併入 `main` |

## 需要的東西

- Quest 3（或其他能配對 Touch Pro 的頭顯）和 Touch Pro 手把。一般的 Touch 手把要被頭顯的相機看到才能定位，頭顯放在一旁時不適用
- Windows 10 或 11，Python 3（開發時用 3.11），`py -m pip install numpy`
- 手把資料進 PC 的方式，二選一：
  - **頭顯直連**（建議）：在頭顯裡側載一個小程式，PC 上不需要 SteamVR 和串流程式。見下面「頭顯直連」
  - **SteamVR**：需要把頭顯連上 SteamVR 的串流程式（開發時用 Virtual Desktop），另外 `py -m pip install openvr`
- 螢幕不用設定：程式會列出每個螢幕的型號、實際解析度、更新率和大概的吋數，預設自動選最大的那個（通常就是電視），也可以自己指定。校正量的是螢幕在房間裡的位置，所以之後換解析度、遊戲用自己的解析度進全螢幕，都不用重新校正

## 用法

1. 用不透光膠帶貼住頭顯內側的接近感測器，讓它不會待機。
2. 戴上頭顯連上 SteamVR，確認頭顯裡是空白場景，然後把頭顯固定放好，之後不要移動它。
3. 雙擊 `QuestGun.bat`（要玩雙人就用 `QuestGun2P.bat`，見下面「雙人模式」），在設定視窗確認螢幕、選慣用手和手把資料來源，按「開始」。
4. 第一次會進校正：先用手把碰螢幕的四個角，再到平常玩的位置瞄準畫面上的十字扣扳機。
5. 熱鍵：F8 暫停、F9 重新校正、F10 回設定視窗。按住搖桿 3 秒進出準心調整模式。

預設按鍵：扳機＝滑鼠左鍵，側握和 B 鍵＝右鍵，A 鍵＝中鍵，按搖桿＝鍵盤 5。

注意事項：

- Virtual Desktop 裡「在電腦上模擬手把」的選項要關掉。
- SteamVR 開著時從 Steam 啟動遊戲，遊戲可能被放進頭顯裡的劇院模式，幀數會掉很多。退出劇院模式即可。
- 運作中的重要事件會附上時間寫進 `questgun_events.txt`：追蹤中斷、螢幕換解析度、遊戲被切到背景時是哪個視窗在前景。遊戲莫名其妙跳出來時先看這個檔。

## 雙人模式

另一支手把當 2P。1P 照舊送滑鼠；2P 的瞄準點寫進共享記憶體 `QuestGun_P2`，由遊戲外掛 v1.1.0 直接讀；2P 的按鍵送到一支虛擬 Xbox 手把，所以加入遊戲、暫停、接關都走遊戲原本的手把流程。目前只支援死亡鬼屋 重製版。

1. 安裝虛擬手把（一次）：`py -3.11 -m pip install vgamepad`，過程中會跳出 ViGEmBus 驅動的安裝精靈。
2. 關掉遊戲，雙擊 `Install2PPlugin.bat` 把遊戲外掛換成 v1.1.0。`Restore1PPlugin.bat` 換回 v1.0.1。
3. 雙擊 `QuestGun2P.bat`，勾「雙人模式（2P）」後按「開始」。第一次會請 2P 做瞄準校正；螢幕位置沿用 1P 量到的。
4. 遊戲用多人模式開新遊戲，2P 按任一顆鍵加入。

2P 預設按鍵（對過遊戲實際的手把配置）：扳機＝RT 開槍，側握＝LT 換彈，X／A 鍵＝A 確認與復活，Y／B 鍵＝X 買接關幣，按搖桿＝START。要改就編輯 `questgun_settings.json` 的 `p2_bindings`。

限制：

- 2P 的準心位置是以遊戲畫面佔滿校正的那個螢幕來算的，要用全螢幕玩。
- 2P 還沒有準心調整模式。
- 兩個 `.bat` 會從 Steam 的遊戲庫清單找遊戲裝在哪裡。找不到時，把遊戲資料夾拖到 `.bat` 檔上。

## 頭顯直連（QuestGun Link，不需要 SteamVR）

原本的做法要開串流程式和 SteamVR，PC 得多畫、多編碼一份沒人看的 VR 畫面。直連是在頭顯裡裝一個小程式 QuestGun Link，它只把必要的資料用 UDP 送給 PC：

- 兩支手把相對於頭顯的位置和方向
- 扳機、側握的類比值，A／B／X／Y、搖桿
- 追蹤狀態、流水號、頭顯有沒有在動
- PC 送回去的只有手把震動

每包 156 位元組，每秒 72 到 120 包（跟頭顯的更新率）。頭顯裡是黑畫面，不解碼影像。校正、遊戲外掛、雙人模式都照舊。

**狀態：2026-12-12 第一次實機測試通過。** 在 Windows 上用 `BuildLink.bat` 一次編成 APK、裝進頭顯並啟動，PC 端自動找到頭顯，校正後可以進遊戲玩，全程沒有開 SteamVR 和串流程式。當天的診斷：頭顯 90 Hz，每秒收到 90 包，取樣 4 秒沒有掉包，兩包間隔平均 11.1 毫秒、最久 31.6 毫秒，PC 端佔一顆核心的 3%。還沒有長時間遊玩的紀錄。

### 編譯和安裝（一次）

1. 在 PC 安裝 [Android Studio](https://developer.android.com/studio)，開一次並跑完安裝精靈（它會裝好 JDK、Android SDK 和 adb）。
2. 頭顯開啟開發者模式（在手機的 Meta Horizon App 裡），用 USB 接上 PC，戴上頭顯按「允許 USB 偵錯」。
3. 雙擊 `BuildLink.bat`。第一次會下載 Gradle、NDK、CMake，大約 2 到 3 GB、10 到 20 分鐘。編好的檔案是 `QuestGunLink.apk`，腳本會問要不要直接裝進頭顯並啟動。

不接 USB 也可以：把 `QuestGunLink.apk` 用 SideQuest 或 Meta Quest Developer Hub 裝進去。在 Mac 或 Linux 上編：`cd link && ./gradlew assembleDebug`（要先設好 `ANDROID_HOME`）。

### 用法

1. 照舊貼住接近感測器，把頭顯固定放好。
2. 啟動 QuestGun Link：頭顯接著 USB 時雙擊 `LinkStart.bat`（會順便顯示頭顯的 IP 和程式的記錄）；或在頭顯的應用程式庫裡，篩選「未知來源」找到它。頭顯裡會是黑畫面。
3. 開 QuestGun 的設定視窗，「手把資料來源」選「頭顯直連（QuestGun Link）」，按「開始」。自動找不到頭顯時，把頭顯的 IP 填進去。
4. 第一次用直連要重新校正。兩種來源的手把座標定義不同，各有自己的校正檔，切回 SteamVR 時原本的校正還在。

SteamVR 和 Virtual Desktop 都不用開。設定視窗的「診斷」在直連時會改成檢查封包的到達率、間隔和掉包數。

### 注意

- PC 和頭顯要在同一個區域網路。連線由 PC 主動發起，頭顯只回覆給打招呼的那一台。
- 頭顯端不驗證來源：同一個網路上知道這個埠（UDP 28570）的裝置都可以要到手把資料。資料只有手把姿態和按鍵。
- QuestGun Link 要留在前景。頭顯裡叫出選單時，手把資料會暫停，PC 端會顯示原因。
- 封包格式定義在 `link/app/src/main/cpp/protocol.h`，PC 端對應的是 `questgun.py` 裡的 `LINK_STATE`、`LINK_HELLO`、`LINK_HAPTIC`。

## 死亡鬼屋 重製版的外掛

這款遊戲的準心是用滑鼠移動量推算的，不看游標位置，所以需要 `plugin/` 裡的 BepInEx 外掛，讓準心直接跟著游標走。

- 需要 BepInEx 5.4.x。
- 單人：把 `plugin/v1.0.1-1P/QuestGunAbsoluteAim.dll` 複製到遊戲的 `BepInEx\plugins\`。
- 雙人：改用 `plugin/v1.1.0-2P/` 裡的那一個。沒開雙人模式時，它對 1P 的行為和 v1.0.1 相同。
- F7 可以開關。移除 DLL 就回到原本的行為。

原始碼是 `plugin/QuestGunAbsoluteAim.cs`。編譯時參考遊戲和 BepInEx 的組件（不包含在這個 repo 裡）：

```
mcs -target:library -optimize+ -out:QuestGunAbsoluteAim.dll -r:BepInEx.dll -r:0Harmony.dll -r:UnityEngine.dll -r:UnityEngine.CoreModule.dll -r:UnityEngine.InputLegacyModule.dll -r:Rewired_Core.dll QuestGunAbsoluteAim.cs
```

## 檔案

| 檔案 | 用途 |
|---|---|
| `questgun.py` | 橋接程式（設定視窗、校正、主迴圈、診斷） |
| `QuestGun.bat` | 雙擊啟動 |
| `QuestGun2P.bat` | 雙擊啟動，並檢查虛擬手把有沒有裝好 |
| `Install2PPlugin.bat`、`Restore1PPlugin.bat` | 把遊戲裡的外掛換成雙人版，或換回單人版 |
| `tests/test_2p.py` | 雙人路徑的離線測試（假的手把資料，不需要 VR） |
| `link/` | 頭顯端小程式 QuestGun Link 的原始碼（原生 OpenXR，C++） |
| `BuildLink.bat` | 編譯 QuestGun Link，並可直接裝進 USB 接著的頭顯 |
| `LinkStart.bat` | 在 USB 接著的頭顯上啟動 QuestGun Link，顯示頭顯的 IP 和程式記錄 |
| `tests/test_link.py` | 直連路徑的離線測試（假的頭顯，不需要 VR） |
| `tests/test_monitor.py` | 螢幕偵測、自動選螢幕、換解析度、外掛安裝的離線測試 |
| `build_exe.bat` | 用 PyInstaller 打包成 exe（還沒實際跑過） |
| `plugin/` | 死亡鬼屋 重製版的外掛原始碼和編譯好的 DLL |

設定、校正和診斷輸出（`questgun_*.json`、`questgun_*.txt`）是每台電腦各自的，不進版本控制。

## 還沒驗證的

- 頭顯直連（QuestGun Link）只有第一次上機的結果：還沒長時間玩過，也沒有和 SteamVR 模式比過遊戲幀數。
- 換到沙發另一端，準心會不會偏。
- 頭顯關機重開之後，舊的校正還能不能用。
- 其他光槍遊戲和模擬器都還沒有實測。
- 螢幕的型號、吋數偵測，和 Steam 遊戲庫的搜尋，只在離線測試裡驗證過邏輯，還沒有在各種螢幕組合上實測。

## 用到的專案

- [pyopenvr](https://github.com/cmbruns/pyopenvr)：從 Python 讀 SteamVR 的手把姿態
- [BepInEx](https://github.com/BepInEx/BepInEx) 和 [HarmonyX](https://github.com/BepInEx/HarmonyX)：遊戲外掛的載入與修補
- [vgamepad](https://github.com/yannbouteiller/vgamepad) 和 ViGEmBus：雙人模式的虛擬 Xbox 手把
- [OpenXR](https://github.com/KhronosGroup/OpenXR-SDK) 的 Android 載入器：頭顯直連的小程式用它讀手把

## 聲明

- 這是個人專案，和 Meta、Valve、SEGA 以及遊戲的開發商、發行商都沒有關係。
- 這裡不包含任何遊戲檔案。外掛需要你自己擁有的遊戲才能使用，只改變準心的移動方式。
- 只在作者自己的一套設備上測過（Quest 3、Touch Pro、Windows，SteamVR 路徑用 Virtual Desktop），其他組合不保證能用。遇到問題歡迎開 issue，附上設定視窗「診斷」產生的 `questgun_diag.txt`。

## 授權

[MIT](LICENSE)
