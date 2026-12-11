# QuestGun

把 Meta Quest 的 Touch Pro 手把當成 PC 光槍：遊戲畫面留在電視上，手把指哪裡就打哪裡。

*Use Meta Quest Touch Pro controllers as a PC light gun. The game stays on your TV; the headset sits on a table as a fixed reference, and a small Python bridge turns where the controller points into an absolute mouse position. Includes a BepInEx plugin that gives The House of the Dead: Remake true point-and-shoot aiming. Documentation is in Traditional Chinese.*

Touch Pro 靠手把上的相機自我定位，所以頭顯不用戴，固定放在一旁當基準就好。程式讀手把相對於頭顯的姿態，算出槍口指向電視上的哪一點，再把滑鼠游標移過去。

## 分支

| 分支 | 內容 | 狀態 |
|---|---|---|
| `main` | 單人版 | 死亡鬼屋 重製版 1P 實機穩定 |
| `stable-1p-v1.0` | 2026-12-10 存檔的單人穩定版，只留作還原點，不再更新 | 同上 |
| `2p` | 雙人版：另一支手把當 2P | 2026-12-11 實機可穩定遊玩 |

## 需要的東西

- Quest 3（或其他能配對 Touch Pro 的頭顯）和 Touch Pro 手把
- 把頭顯連上 PC 的 SteamVR 的串流程式。開發時用的是 Virtual Desktop
- Windows、Python 3.11
- `pip install openvr numpy`

## 用法

1. 用不透光膠帶貼住頭顯內側的接近感測器，讓它不會待機。
2. 戴上頭顯連上 SteamVR，確認頭顯裡是空白場景，然後把頭顯固定放好，之後不要移動它。
3. 雙擊 `QuestGun.bat`，在設定視窗選螢幕和慣用手，按「開始」。
4. 第一次會進校正：先用手把碰螢幕的四個角，再到平常玩的位置瞄準畫面上的十字扣扳機。
5. 熱鍵：F8 暫停、F9 重新校正、F10 回設定視窗。按住搖桿 3 秒進出準心調整模式。

預設按鍵：扳機＝滑鼠左鍵，側握和 B 鍵＝右鍵，A 鍵＝中鍵，按搖桿＝鍵盤 5。

注意事項：

- Virtual Desktop 裡「在電腦上模擬手把」的選項要關掉。
- SteamVR 開著時從 Steam 啟動遊戲，遊戲可能被放進頭顯裡的劇院模式，幀數會掉很多。退出劇院模式即可。

## 死亡鬼屋 重製版的外掛

這款遊戲的準心是用滑鼠移動量推算的，不看游標位置，所以需要 `plugin/` 裡的 BepInEx 外掛，讓準心直接跟著游標走。

- 需要 BepInEx 5.4.x。
- 把 `plugin/v1.0.1-1P/QuestGunAbsoluteAim.dll` 複製到遊戲的 `BepInEx\plugins\`。
- F7 可以開關。移除 DLL 就回到原本的行為。

原始碼是 `plugin/QuestGunAbsoluteAim.cs`。編譯時參考遊戲和 BepInEx 的組件（不包含在這個 repo 裡）：

```
mcs -target:library -optimize+ -out:QuestGunAbsoluteAim.dll -r:BepInEx.dll -r:0Harmony.dll -r:UnityEngine.dll -r:UnityEngine.CoreModule.dll -r:UnityEngine.InputLegacyModule.dll QuestGunAbsoluteAim.cs
```

## 檔案

| 檔案 | 用途 |
|---|---|
| `questgun.py` | 橋接程式（設定視窗、校正、主迴圈、診斷） |
| `QuestGun.bat` | 雙擊啟動 |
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

## 聲明

- 這是個人專案，和 Meta、Valve、SEGA 以及遊戲的開發商、發行商都沒有關係。
- 這裡不包含任何遊戲檔案。外掛需要你自己擁有的遊戲才能使用，只改變準心的移動方式。
- 只在作者自己的一套設備上測過（Quest 3、Touch Pro、Virtual Desktop、Windows），其他組合不保證能用。

## 授權

[MIT](LICENSE)
