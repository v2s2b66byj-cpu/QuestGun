// QuestGun Absolute Aim — a tiny BepInEx plugin for THE HOUSE OF THE DEAD: Remake.
// Player 1: the crosshair follows the Windows cursor position instead of accumulating mouse movement.
// Player 2 (new in 1.1.0): while QuestGun is running in two-player mode it publishes player 2's aim point in a
// small block of shared memory ("QuestGun_P2"); the crosshair of player 2 follows that point. Player 2's buttons
// still come from a gamepad (QuestGun's virtual one), so joining, pausing and menus stay the game's own code.
// When QuestGun is not publishing, player 2 behaves exactly as in the unmodified game.
// Everything else in the game is untouched. Remove this DLL from BepInEx\plugins to get the original behaviour back.
using System;
using System.Reflection;
using System.Runtime.InteropServices;
using BepInEx;
using BepInEx.Configuration;
using BepInEx.Logging;
using HarmonyLib;
using UnityEngine;

[BepInPlugin("questgun.hotdr.absoluteaim", "QuestGun Absolute Aim", "1.1.0")]
public class QuestGunAbsoluteAim : BaseUnityPlugin
{
    static ManualLogSource Log;
    static ConfigEntry<bool> Enabled;
    static ConfigEntry<bool> UnlockCursor;
    static ConfigEntry<KeyCode> ToggleKey;
    static ConfigEntry<bool> Player2Enabled;

    static FieldInfo fThisPlayer, fCrosshair;
    static MethodInfo mMovePositionRaw;
    static PropertyInfo pControllerType;
    static readonly object[] moveArgs = new object[1];
    static bool broken, firstMoveLogged;
    static int lastControllerType = -99, controllerLogCount;

    // ---- player 2: aim point published by QuestGun through shared memory ----
    const string P2_MAP_NAME = "QuestGun_P2";
    const int P2_MAP_SIZE = 32;
    const uint P2_MAGIC = 0x32504751;            // "QGP2"
    const float P2_TIMEOUT = 0.5f;               // seconds without a new sample before player 2 falls back to the game's own aiming
    static IntPtr p2Handle = IntPtr.Zero, p2View = IntPtr.Zero;
    static readonly byte[] p2Buf = new byte[P2_MAP_SIZE];
    static uint p2Counter;
    static float p2LastChange = -100f, p2NextOpen;
    static bool p2Broken, p2WasLive, p2FirstMoveLogged, p2BindingsLogged;
    static int p2LastControllerType = -99, p2ControllerLogCount;

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern IntPtr OpenFileMappingW(uint dwDesiredAccess, bool bInheritHandle, string lpName);
    [DllImport("kernel32.dll", SetLastError = true)]
    static extern IntPtr MapViewOfFile(IntPtr hFileMappingObject, uint dwDesiredAccess, uint dwFileOffsetHigh, uint dwFileOffsetLow, UIntPtr dwNumberOfBytesToMap);

    void Awake()
    {
        Log = Logger;
        Enabled = Config.Bind("General", "Enabled", true,
            "Player 1 crosshair follows the cursor position (absolute aiming). Set false to restore the game's own aiming.");
        UnlockCursor = Config.Bind("General", "UnlockCursor", true,
            "Stop the game from locking the cursor to the centre of the window, which absolute aiming needs.");
        ToggleKey = Config.Bind("General", "ToggleKey", KeyCode.F7,
            "Key that switches absolute aiming on and off while playing.");
        Player2Enabled = Config.Bind("Player2", "Enabled", true,
            "Player 2 crosshair follows the aim point published by QuestGun (two-player mode). Has no effect while QuestGun is not publishing.");
        try
        {
            Log.LogMessage("Game version: " + Application.version + ", Unity " + Application.unityVersion);
            string[] pads = Input.GetJoystickNames();
            Log.LogMessage("Game controllers seen by the game: " + (pads.Length == 0 ? "none" : string.Join(" | ", pads)));
            Type tInput = AccessTools.TypeByName("HD_InputManager");
            Type tPlayer = AccessTools.TypeByName("HD_Player");
            Type tCrosshair = AccessTools.TypeByName("HD_Crosshair");
            if (tInput == null || tPlayer == null || tCrosshair == null)
            {
                Log.LogError("Game classes not found (HD_InputManager / HD_Player / HD_Crosshair). Plugin inactive.");
                return;
            }
            fThisPlayer = AccessTools.Field(tPlayer, "ThisPlayer");
            fCrosshair = AccessTools.Field(tPlayer, "crosshairScript");
            mMovePositionRaw = AccessTools.Method(tCrosshair, "MovePositionRaw");
            MethodInfo handleAiming = AccessTools.Method(tInput, "handleAiming");
            if (fThisPlayer == null || fCrosshair == null || mMovePositionRaw == null || handleAiming == null)
            {
                Log.LogError("Expected members not found: ThisPlayer=" + (fThisPlayer != null) + " crosshairScript=" + (fCrosshair != null)
                    + " MovePositionRaw=" + (mMovePositionRaw != null) + " handleAiming=" + (handleAiming != null) + ". Plugin inactive.");
                return;
            }
            Harmony harmony = new Harmony("questgun.hotdr.absoluteaim");
            BindingFlags flags = BindingFlags.Static | BindingFlags.NonPublic;
            harmony.Patch(handleAiming, new HarmonyMethod(typeof(QuestGunAbsoluteAim).GetMethod("HandleAimingPrefix", flags)));
            Log.LogMessage("Patched HD_InputManager.handleAiming");

            Type tCursor = AccessTools.TypeByName("MegaPixel.ApplicationManagement.MP_CursorSetterModule");
            MethodInfo lockMode = tCursor == null ? null : AccessTools.Method(tCursor, "changeCursorLockMode");
            if (lockMode != null)
            {
                harmony.Patch(lockMode, new HarmonyMethod(typeof(QuestGunAbsoluteAim).GetMethod("CursorLockPrefix", flags)));
                Log.LogMessage("Patched MP_CursorSetterModule.changeCursorLockMode");
            }
            else
            {
                Log.LogWarning("changeCursorLockMode not found; the cursor may stay locked.");
            }
            Log.LogMessage("Ready. Absolute aiming is " + (Enabled.Value ? "ON" : "OFF") + ". Toggle key: " + ToggleKey.Value
                + ". Player 2 follows QuestGun: " + (Player2Enabled.Value ? "ON (when QuestGun two-player mode is running)" : "OFF"));
        }
        catch (Exception e)
        {
            Log.LogError("Setup failed, plugin inactive: " + e);
        }
    }

    void Update()
    {
        if (Input.GetKeyDown(ToggleKey.Value))
        {
            Enabled.Value = !Enabled.Value;
            Log.LogMessage("Absolute aiming " + (Enabled.Value ? "ON" : "OFF"));
        }
        if (Player2Enabled.Value && !p2Broken)
        {
            try
            {
                bool live = P2Poll();
                if (live != p2WasLive)
                {
                    p2WasLive = live;
                    Log.LogMessage(live ? "Player 2: QuestGun aim data is arriving. Player 2's crosshair now follows it."
                                        : "Player 2: QuestGun aim data stopped. Player 2 is back on the game's own aiming.");
                }
            }
            catch (Exception e)
            {
                p2Broken = true;
                Log.LogError("Player 2 channel failed and has been switched off for this session: " + e);
            }
        }
    }

    // Opens the shared memory when QuestGun has created it, and reports whether fresh samples are arriving.
    static bool P2Poll()
    {
        float now = Time.unscaledTime;
        if (p2View == IntPtr.Zero)
        {
            if (now < p2NextOpen) return false;
            p2NextOpen = now + 1f;
            p2Handle = OpenFileMappingW(0x0004 /* FILE_MAP_READ */, false, P2_MAP_NAME);
            if (p2Handle == IntPtr.Zero) return false;                 // QuestGun is not running in two-player mode
            p2View = MapViewOfFile(p2Handle, 0x0004, 0, 0, (UIntPtr)P2_MAP_SIZE);
            if (p2View == IntPtr.Zero)
            {
                Log.LogWarning("Player 2: shared memory exists but could not be mapped (error " + Marshal.GetLastWin32Error() + ").");
                return false;
            }
            Log.LogMessage("Player 2: connected to QuestGun shared memory.");
        }
        Marshal.Copy(p2View, p2Buf, 0, P2_MAP_SIZE);
        if (BitConverter.ToUInt32(p2Buf, 0) != P2_MAGIC) return false;
        uint counter = BitConverter.ToUInt32(p2Buf, 8);
        if (counter != p2Counter)
        {
            p2Counter = counter;
            p2LastChange = now;
        }
        return now - p2LastChange < P2_TIMEOUT;
    }

    // Player 2. Returns true to let the game's own aiming run (no QuestGun data), false when we handled it.
    static bool HandlePlayer2(object _player, object _playerInput, object _controller)
    {
        if (p2Broken || !Player2Enabled.Value) return true;
        int controllerType = -1;
        if (_controller != null)
        {
            if (pControllerType == null) pControllerType = _controller.GetType().GetProperty("type");
            if (pControllerType != null) controllerType = Convert.ToInt32(pControllerType.GetValue(_controller, null));
        }
        if (controllerType != p2LastControllerType)
        {
            if (p2ControllerLogCount++ < 60)
                Log.LogMessage("P2 active controller changed: " + p2LastControllerType + " -> " + controllerType
                    + " (0=Keyboard 1=Mouse 2=Joystick -1=none) at t=" + Time.unscaledTime.ToString("F1"));
            p2LastControllerType = controllerType;
        }
        if (!p2BindingsLogged && controllerType == 2)
        {
            p2BindingsLogged = true;
            try { LogPlayer2Bindings(_playerInput); }
            catch (Exception e) { Log.LogWarning("Could not list player 2's gamepad bindings: " + e.Message); }
        }
        if (!P2Poll()) return true;
        uint flags = BitConverter.ToUInt32(p2Buf, 12);
        if ((flags & 1u) != 0)                                         // bit 0: the gun is pointing at the screen plane
        {
            Component crosshair = fCrosshair.GetValue(_player) as Component;
            if (crosshair == null) return true;
            float x = BitConverter.ToSingle(p2Buf, 16), y = BitConverter.ToSingle(p2Buf, 20);   // 0..1 from the top-left corner
            Vector3 target = new Vector3(x * Screen.width, (1f - y) * Screen.height, 0f);
            Vector3 delta = target - crosshair.transform.position;
            delta.z = 0f;
            moveArgs[0] = delta;
            mMovePositionRaw.Invoke(crosshair, moveArgs);
            if (!p2FirstMoveLogged)
            {
                p2FirstMoveLogged = true;
                Log.LogMessage("Player 2 first absolute move OK. aim=(" + x.ToString("F3") + ", " + y.ToString("F3") + ") crosshair="
                    + crosshair.transform.position + " screen=" + Screen.width + "x" + Screen.height);
            }
        }
        return false;                                                  // QuestGun is driving player 2: ignore the gamepad stick
    }

    // Writes which gamepad buttons the game has bound for player 2, so QuestGun's virtual gamepad can be matched to them.
    static void LogPlayer2Bindings(object playerInput)
    {
        Rewired.Player player = playerInput as Rewired.Player;
        if (player == null) return;
        string[] names = { "Shoot", "Reload", "Pause", "Accept", "Cancel", "Revive", "BuyToken", "CenterCrosshair", "NextWeapon", "PrevWeapon", "Skip" };
        int[] ids = { 1, 2, 16, 9, 10, 87, 88, 89, 13, 14, 11 };
        for (int i = 0; i < ids.Length; i++)
        {
            string found = "";
            foreach (Rewired.ActionElementMap map in player.controllers.maps.ElementMapsWithAction(Rewired.ControllerType.Joystick, ids[i], false))
                found += (found.Length > 0 ? ", " : "") + map.elementIdentifierName;
            Log.LogMessage("P2 gamepad binding: " + names[i] + " = " + (found.Length > 0 ? found : "(none)"));
        }
    }

    // Runs instead of the game's own aiming code for player 1. Returning true lets the original run.
    static bool HandleAimingPrefix(object _player, object _playerInput, object _controller)
    {
        if (_player == null) return true;
        int playerIndex;
        try { playerIndex = Convert.ToInt32(fThisPlayer.GetValue(_player)); }
        catch (Exception) { return true; }
        if (playerIndex != 0)
        {
            if (playerIndex != 1) return true;
            try { return HandlePlayer2(_player, _playerInput, _controller); }
            catch (Exception e)
            {
                p2Broken = true;
                Log.LogError("Player 2 absolute aiming failed and has been switched off for this session: " + e);
                return true;
            }
        }
        if (broken || !Enabled.Value) return true;
        try
        {
            int controllerType = -1;
            if (_controller != null)
            {
                if (pControllerType == null) pControllerType = _controller.GetType().GetProperty("type");
                if (pControllerType != null) controllerType = Convert.ToInt32(pControllerType.GetValue(_controller, null));
            }
            if (controllerType != lastControllerType)
            {
                // Logged so we can see whether the game keeps flipping between mouse and gamepad for player 1.
                if (controllerLogCount++ < 60)
                    Log.LogMessage("P1 active controller changed: " + lastControllerType + " -> " + controllerType
                        + " (0=Keyboard 1=Mouse 2=Joystick -1=none) at t=" + Time.unscaledTime.ToString("F1"));
                lastControllerType = controllerType;
            }
            // Rewired ControllerType: Keyboard = 0, Mouse = 1, Joystick = 2. A gamepad keeps the original aiming,
            // except while QuestGun is driving player 2: then the only gamepad activity is QuestGun's virtual pad,
            // which must not take player 1's crosshair away from the cursor.
            if (controllerType == 2 && !p2WasLive) return true;
            Component crosshair = fCrosshair.GetValue(_player) as Component;
            if (crosshair == null) return true;
            Vector3 delta = Input.mousePosition - crosshair.transform.position;
            delta.z = 0f;
            moveArgs[0] = delta;
            mMovePositionRaw.Invoke(crosshair, moveArgs);        // the game's own method, so its screen clamping still applies
            if (!firstMoveLogged)
            {
                firstMoveLogged = true;
                Log.LogMessage("First absolute move OK. mouse=" + Input.mousePosition + " crosshair=" + crosshair.transform.position
                    + " screen=" + Screen.width + "x" + Screen.height);
            }
            return false;
        }
        catch (Exception e)
        {
            broken = true;
            Log.LogError("Absolute aiming failed and has been switched off for this session: " + e);
            return true;
        }
    }

    static void CursorLockPrefix(ref CursorLockMode _cursorLockMode)
    {
        if (Enabled.Value && UnlockCursor.Value) _cursorLockMode = CursorLockMode.None;
    }
}
