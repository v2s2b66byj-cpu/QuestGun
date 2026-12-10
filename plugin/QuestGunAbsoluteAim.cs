// QuestGun Absolute Aim — a tiny BepInEx plugin for THE HOUSE OF THE DEAD: Remake.
// It changes one thing only: player 1's crosshair follows the Windows cursor position
// instead of accumulating mouse movement. Everything else in the game is untouched.
// Remove this DLL from BepInEx\plugins to get the original behaviour back.
using System;
using System.Reflection;
using BepInEx;
using BepInEx.Configuration;
using BepInEx.Logging;
using HarmonyLib;
using UnityEngine;

[BepInPlugin("questgun.hotdr.absoluteaim", "QuestGun Absolute Aim", "1.0.1")]
public class QuestGunAbsoluteAim : BaseUnityPlugin
{
    static ManualLogSource Log;
    static ConfigEntry<bool> Enabled;
    static ConfigEntry<bool> UnlockCursor;
    static ConfigEntry<KeyCode> ToggleKey;

    static FieldInfo fThisPlayer, fCrosshair;
    static MethodInfo mMovePositionRaw;
    static PropertyInfo pControllerType;
    static readonly object[] moveArgs = new object[1];
    static bool broken, firstMoveLogged;
    static int lastControllerType = -99, controllerLogCount;

    void Awake()
    {
        Log = Logger;
        Enabled = Config.Bind("General", "Enabled", true,
            "Player 1 crosshair follows the cursor position (absolute aiming). Set false to restore the game's own aiming.");
        UnlockCursor = Config.Bind("General", "UnlockCursor", true,
            "Stop the game from locking the cursor to the centre of the window, which absolute aiming needs.");
        ToggleKey = Config.Bind("General", "ToggleKey", KeyCode.F7,
            "Key that switches absolute aiming on and off while playing.");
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
            Log.LogMessage("Ready. Absolute aiming is " + (Enabled.Value ? "ON" : "OFF") + ". Toggle key: " + ToggleKey.Value);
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
    }

    // Runs instead of the game's own aiming code for player 1. Returning true lets the original run.
    static bool HandleAimingPrefix(object _player, object _controller)
    {
        if (broken || !Enabled.Value || _player == null) return true;
        try
        {
            if (Convert.ToInt32(fThisPlayer.GetValue(_player)) != 0) return true;      // player 2 keeps the original aiming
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
            // Rewired ControllerType: Keyboard = 0, Mouse = 1, Joystick = 2. A gamepad keeps the original aiming.
            if (controllerType == 2) return true;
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
