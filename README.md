# QuestGun

把 Meta Quest 的 Touch Pro 手把當成 PC 光槍：遊戲畫面留在電視上，手把指哪裡就打哪裡。

*Use Meta Quest Touch Pro controllers as a PC light gun. The game stays on your TV; the headset sits on a table as a fixed reference, and a small Python bridge turns where the controller points into an absolute mouse position. Includes a BepInEx plugin that gives The House of the Dead: Remake true point-and-shoot aiming. Documentation is in Traditional Chinese.*

Touch Pro 靠手把上的相機自我定位，所以頭顯不用戴，固定放在一旁當基準就好。程式讀手把相對於頭顯的姿態，算出槍口指向電視上的哪一點，再把滑鼠游標移過去。

## 分支

| 分支 | 內容 | 狀態 |
|---|---|---|
| `main` | 單人和雙人都在這裡 | 死亡鬼屋 重製版 1P、2P 都實機可穩定遊玩 |
| `stable-1p-v1.0` | 2026-12-10 存檔的單人穩定版，只留作還原點，不再更新 | 只有 1P |
| `2p` | 雙人版當初的開發分支 | 2026-12-11 已併入 `main` |

## 需要的東西

- Quest 3（或其他能配對 Touch Pro 的頭顯）和 Touch Pro 手把
- 把頭顯連上 PC 的 SteamVR 的串流程式。開發時用的是 Virtual Desktop
- Windows、Python 3.11
- `pip install openvr numpy`

## 用法

1. 用不透光膠帶貼住頭顯內側的接近感測器，讓它不會待機。
2. 戴上頭顯連上 SteamVR，確認頭顯裡是空白場景，然後把頭顯固定放好，之後不要移動它。
3. 雙擊 `QuestGun.bat`（要玩雙人就用 `QuestGun2P.bat`，見下面「雙人模式」），在設定視窗選螢幕和慣用手，按「開始」。
4. 第一次會進校正：先用手把碰螢幕的四個角，再到平常玩的位置瞄準畫面上的十字扣扳機。
5. 熱鍵：F8 暫停、F9 重新校正、F10 回設定視窗。按住搖桿 3 秒進出準心調整模式。

預設按鍵：扳機＝滑鼠左鍵，側握和 B 鍵＝右鍵，A 鍵＝中鍵，按搖桿＝鍵盤 5。

注意事項：

- Virtual Desktop 裡「在電腦上模擬手把」的選項要關掉。
- SteamVR 開著時從 Steam 啟動遊戲，遊戲可能被放進頭顯裡的劇院模式，幀數會掉很多。退出劇院模式即可。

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
- 兩個 `.bat` 裡的遊戲路徑寫的是 Steam 的預設安裝位置。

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
| `build_exe.bat` | 用 PyInstaller 打包成 exe（還沒實際跑過） |
| `plugin/` | 死亡鬼屋 重製版的外掛原始碼和編譯好的 DLL |

設定、校正和診斷輸出（`questgun_*.json`、`questgun_*.txt`）是每台電腦各自的，不進版本控制。

## 還沒驗證的

- 換到沙發另一端，準心會不會偏。
- 頭顯關機重開之後，舊的校正還能不能用。
- 其他光槍遊戲和模擬器都還沒有實測。

## 用到的專案

- [pyopenvr](https://github.com/cmbruns/pyopenvr)：從 Python 讀 SteamVR 的手把姿態
- [BepInEx](https://github.com/BepInEx/BepInEx) 和 [HarmonyX](https://github.com/BepInEx/HarmonyX)：遊戲外掛的載入與修補
- [vgamepad](https://github.com/yannbouteiller/vgamepad) 和 ViGEmBus：雙人模式的虛擬 Xbox 手把

## 聲明

- 這是個人專案，和 Meta、Valve、SEGA 以及遊戲的開發商、發行商都沒有關係。
- 這裡不包含任何遊戲檔案。外掛需要你自己擁有的遊戲才能使用，只改變準心的移動方式。
- 只在作者自己的一套設備上測過（Quest 3、Touch Pro、Virtual Desktop、Windows），其他組合不保證能用。

## 授權

[MIT](LICENSE)
