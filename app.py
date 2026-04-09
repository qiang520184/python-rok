import ctypes
import json
import platform
import threading
import time
from ctypes import wintypes
from pathlib import Path
from typing import Callable, Dict, Optional

import tkinter as tk
from tkinter import filedialog, messagebox
from pynput import keyboard, mouse


class MacroApp:
    def __init__(self, root: tk.Tk) -> None:
        self.is_windows = platform.system().lower().startswith("win")
        self.user32 = ctypes.windll.user32 if self.is_windows else None
        self._enable_dpi_awareness()

        self.root = root
        self.root.title("Python 桌面按键精灵 - 功能1")
        self.root.geometry("820x640")

        self.events = []
        self.recording = False
        self.recording_paused = False
        self.pending_record_start = False
        self.playing = False
        self.record_start = 0.0
        self.pause_started_at = None
        self.pause_total_duration = 0.0
        self.record_delay_seconds = 5.0
        self.trim_head_seconds = 0.0
        self.record_start_timer_id = None
        self.last_move_time = 0.0
        self.last_move_pos = None
        self.move_interval = 0.02
        self.move_min_distance = 3
        self.stop_corner_threshold = 2
        self.stop_corner_enabled = True
        self.emergency_stop_requested = False
        self.record_anchor_rect = None
        self.current_script_path: Optional[Path] = None
        self.script_window_binding = None

        self.mouse_listener = None
        self.keyboard_listener = None
        self.play_thread = None
        self.stop_playback_flag = threading.Event()

        self.hotkey_listener = None
        self.hotkey_capture_listener = None
        self.hotkey_capture_seen_modifiers = set()
        self.hotkey_capture_last_non_modifier = None
        self.hotkey_capture_target_action: Optional[str] = None
        self.hotkey_capture_paused_bindings: Dict[str, str] = {}

        self.hotkey_dialog = None
        self.hotkey_binding_vars: Dict[str, tk.StringVar] = {}
        self.hotkey_capture_tip_var: Optional[tk.StringVar] = None

        self.hotkey_config_path = Path("hotkey_config.json")
        self.hotkey_bindings: Dict[str, str] = {}

        self.bound_window = None
        self.pending_bind_window = False

        self.mouse_controller = mouse.Controller()
        self.keyboard_controller = keyboard.Controller()
        self.hotkey_action_handlers: Dict[str, Callable[[], None]] = {
            "开始录制": self.start_recording,
            "暂停/继续录制": self.toggle_record_pause,
            "停止录制": self.stop_recording,
            "保存脚本": self.save_script,
            "加载脚本": self.load_script,
            "播放脚本": self.start_playback,
            "停止播放": self.stop_playback,
        }

        self._build_ui()
        self._load_hotkey_config()
        self._apply_all_hotkeys(show_message=False)

    def _build_ui(self) -> None:
        btn_frame = tk.Frame(self.root)
        btn_frame.pack(padx=12, pady=12, fill=tk.X)

        self.btn_start = tk.Button(btn_frame, text="开始录制", width=12, command=self.start_recording)
        self.btn_start.grid(row=0, column=0, padx=6, pady=6)
        self.btn_stop = tk.Button(btn_frame, text="停止录制", width=12, command=self.stop_recording, state=tk.DISABLED)
        self.btn_stop.grid(row=0, column=1, padx=6, pady=6)
        self.btn_pause = tk.Button(btn_frame, text="暂停录制", width=12, command=self.toggle_record_pause, state=tk.DISABLED)
        self.btn_pause.grid(row=0, column=2, padx=6, pady=6)
        self.btn_save = tk.Button(btn_frame, text="保存脚本", width=12, command=self.save_script)
        self.btn_save.grid(row=0, column=3, padx=6, pady=6)
        self.btn_load = tk.Button(btn_frame, text="加载脚本", width=12, command=self.load_script)
        self.btn_load.grid(row=0, column=4, padx=6, pady=6)
        self.btn_play = tk.Button(btn_frame, text="播放脚本", width=12, command=self.start_playback)
        self.btn_play.grid(row=0, column=5, padx=6, pady=6)
        self.btn_stop_play = tk.Button(btn_frame, text="停止播放", width=12, command=self.stop_playback, state=tk.DISABLED)
        self.btn_stop_play.grid(row=0, column=6, padx=6, pady=6)

        window_frame = tk.LabelFrame(self.root, text="窗口锚定")
        window_frame.pack(padx=12, pady=(0, 8), fill=tk.X)

        self.use_bound_window_var = tk.BooleanVar(value=True)
        tk.Checkbutton(
            window_frame,
            text="录制/回放使用绑定窗口相对坐标",
            variable=self.use_bound_window_var,
            command=self._update_window_binding_label,
        ).grid(row=0, column=0, padx=(10, 8), pady=8, sticky="w")

        self.btn_bind_window = tk.Button(window_frame, text="3秒后绑定前台窗口", width=18, command=self.bind_foreground_window_delayed)
        self.btn_bind_window.grid(row=0, column=1, padx=(4, 6), pady=8)
        self.btn_clear_bound_window = tk.Button(window_frame, text="清除绑定", width=10, command=self.clear_bound_window)
        self.btn_clear_bound_window.grid(row=0, column=2, padx=(4, 10), pady=8)

        self.window_bind_var = tk.StringVar(value="窗口绑定：未绑定")
        tk.Label(window_frame, textvariable=self.window_bind_var, anchor="w").grid(
            row=1, column=0, columnspan=3, padx=10, pady=(0, 8), sticky="w"
        )

        hotkey_frame = tk.LabelFrame(self.root, text="全局快捷键")
        hotkey_frame.pack(padx=12, pady=(0, 8), fill=tk.X)
        self.btn_hotkey_manage = tk.Button(hotkey_frame, text="绑定快捷键...", width=14, command=self.open_hotkey_dialog)
        self.btn_hotkey_manage.grid(row=0, column=0, padx=10, pady=8, sticky="w")
        self.hotkey_status_var = tk.StringVar(value="快捷键状态：未绑定")
        tk.Label(hotkey_frame, textvariable=self.hotkey_status_var, anchor="w").grid(row=0, column=1, padx=8, pady=8, sticky="w")

        self.status_var = tk.StringVar(value="状态：空闲")
        tk.Label(self.root, textvariable=self.status_var, anchor="w").pack(fill=tk.X, padx=12)
        self.info_var = tk.StringVar(value="当前脚本：未加载")
        tk.Label(self.root, textvariable=self.info_var, anchor="w").pack(fill=tk.X, padx=12, pady=(0, 8))

        tk.Label(self.root, text="事件日志：", anchor="w").pack(fill=tk.X, padx=12)
        self.log_text = tk.Text(self.root, height=22)
        self.log_text.pack(fill=tk.BOTH, expand=True, padx=12, pady=(0, 12))
        self.log_text.configure(state=tk.DISABLED)

    def _log(self, msg: str) -> None:
        if threading.current_thread() is threading.main_thread():
            self.log_text.configure(state=tk.NORMAL)
            self.log_text.insert(tk.END, msg + "\n")
            self.log_text.see(tk.END)
            self.log_text.configure(state=tk.DISABLED)
            return
        self.root.after(0, lambda: self._log(msg))

    def _enable_dpi_awareness(self) -> None:
        if not self.is_windows:
            return
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
            return
        except Exception:
            pass
        try:
            self.user32.SetProcessDPIAware()
        except Exception:
            return

    def _now_offset(self) -> float:
        now = time.perf_counter()
        paused_elapsed = (now - self.pause_started_at) if self.pause_started_at is not None else 0.0
        return max(0.0, now - self.record_start - self.pause_total_duration - paused_elapsed)

    def _trim_recorded_events(self, seconds: float) -> None:
        if seconds <= 0 or not self.events:
            return
        original_events = list(self.events)
        trimmed = [e for e in original_events if float(e.get("time", 0.0)) >= seconds]
        if not trimmed:
            # 避免把整段录制裁空，导致“无法播放”。
            self._log(f"[录制] 前 {seconds:.1f} 秒裁剪后无事件，已保留原始录制")
            return
        for e in trimmed:
            e["time"] = max(0.0, float(e.get("time", 0.0)) - seconds)
        self.events = trimmed
        self._log(f"[录制] 已裁剪前 {seconds:.1f} 秒，剩余 {len(self.events)} 个事件")

    def _set_record_control_states(self, *, started: bool, pause_enabled: bool) -> None:
        self.btn_start.configure(state=tk.DISABLED if started else tk.NORMAL)
        self.btn_stop.configure(state=tk.NORMAL if started else tk.DISABLED)
        self.btn_pause.configure(state=tk.NORMAL if pause_enabled else tk.DISABLED)

    def _start_record_listeners(self) -> None:
        self.mouse_listener = mouse.Listener(on_move=self._on_mouse_move, on_click=self._on_mouse_click, on_scroll=self._on_mouse_scroll)
        self.keyboard_listener = keyboard.Listener(on_press=self._on_key_press, on_release=self._on_key_release)
        self.mouse_listener.start()
        self.keyboard_listener.start()

    def _begin_recording_now(self) -> None:
        self.pending_record_start = False
        self.record_start_timer_id = None
        self.recording = True
        self.recording_paused = False
        self.pause_started_at = None
        self.pause_total_duration = 0.0
        self.record_start = time.perf_counter()
        self.last_move_time = 0.0
        self.last_move_pos = None
        self.emergency_stop_requested = False
        self._start_record_listeners()
        self._apply_recording_hotkey_mode()
        self._set_record_control_states(started=True, pause_enabled=True)
        self.btn_pause.configure(text="暂停录制")
        self.status_var.set("状态：正在录制（窗口锚定）" if self.use_bound_window_var.get() and self.bound_window else "状态：正在录制")
        self._log("[录制] 开始（延迟结束，已进入正式录制）")

    def _normalize_hotkey_text(self, value: str) -> Optional[str]:
        text = value.strip().lower().replace(" ", "")
        if not text:
            return None
        aliases = {
            "control": "ctrl", "ctl": "ctrl", "option": "alt", "command": "cmd", "win": "cmd",
            "return": "enter", "escape": "esc",
        }
        parts = [p for p in text.split("+") if p]
        out = []
        for part in parts:
            key = aliases.get(part, part)
            out.append(f"<{key}>" if key in {"ctrl", "alt", "shift", "cmd"} else key)
        return "+".join(out) if out else None

    def _key_to_hotkey_token(self, key) -> Optional[str]:
        if key in {keyboard.Key.ctrl, keyboard.Key.ctrl_l, keyboard.Key.ctrl_r}:
            return "<ctrl>"
        if key in {keyboard.Key.alt, keyboard.Key.alt_l, keyboard.Key.alt_r, keyboard.Key.alt_gr}:
            return "<alt>"
        if key in {keyboard.Key.shift, keyboard.Key.shift_l, keyboard.Key.shift_r}:
            return "<shift>"
        if key in {keyboard.Key.cmd, keyboard.Key.cmd_l, keyboard.Key.cmd_r}:
            return "<cmd>"
        if isinstance(key, keyboard.KeyCode) and key.vk is not None:
            vk = int(key.vk)
            digit_map = {48:"0",49:"1",50:"2",51:"3",52:"4",53:"5",54:"6",55:"7",56:"8",57:"9",96:"0",97:"1",98:"2",99:"3",100:"4",101:"5",102:"6",103:"7",104:"8",105:"9"}
            if vk in digit_map:
                return digit_map[vk]
            if 65 <= vk <= 90:
                return chr(vk).lower()
        if isinstance(key, keyboard.KeyCode) and key.char:
            text = key.char.lower()
            return {"!":"1","@":"2","#":"3","$":"4","%":"5","^":"6","&":"7","*":"8","(":"9",")":"0"}.get(text, text)
        special_map = {
            keyboard.Key.space: "space", keyboard.Key.enter: "enter", keyboard.Key.tab: "tab", keyboard.Key.esc: "esc",
            keyboard.Key.backspace: "backspace", keyboard.Key.delete: "delete", keyboard.Key.up: "up", keyboard.Key.down: "down",
            keyboard.Key.left: "left", keyboard.Key.right: "right", keyboard.Key.home: "home", keyboard.Key.end: "end",
            keyboard.Key.page_up: "page_up", keyboard.Key.page_down: "page_down", keyboard.Key.insert: "insert",
            keyboard.Key.f1:"f1", keyboard.Key.f2:"f2", keyboard.Key.f3:"f3", keyboard.Key.f4:"f4", keyboard.Key.f5:"f5", keyboard.Key.f6:"f6",
            keyboard.Key.f7:"f7", keyboard.Key.f8:"f8", keyboard.Key.f9:"f9", keyboard.Key.f10:"f10", keyboard.Key.f11:"f11", keyboard.Key.f12:"f12",
        }
        return special_map.get(key)

    def _stop_hotkey_listener(self) -> None:
        if self.hotkey_listener:
            self.hotkey_listener.stop()
            self.hotkey_listener = None

    def _trigger_hotkey_action(self, action_name: str) -> None:
        handler = self.hotkey_action_handlers.get(action_name)
        if handler:
            self.root.after(0, lambda: self._run_hotkey_action(action_name, handler))

    def _run_hotkey_action(self, action_name: str, handler: Callable[[], None]) -> None:
        self._log(f"[快捷键] 触发操作：{action_name}")
        handler()

    def _update_hotkey_status_text(self, conflict_count: int = 0) -> None:
        enabled_count = sum(1 for v in self.hotkey_bindings.values() if v.strip())
        if enabled_count == 0:
            self.hotkey_status_var.set("快捷键状态：未绑定")
        elif conflict_count > 0:
            self.hotkey_status_var.set(f"快捷键状态：已绑定 {enabled_count} 项，冲突 {conflict_count} 项")
        else:
            self.hotkey_status_var.set(f"快捷键状态：已绑定 {enabled_count} 项")

    def _apply_all_hotkeys(self, show_message: bool = True) -> None:
        self._stop_hotkey_listener()
        hotkey_map = {}
        used = {}
        conflict_count = 0
        for action_name, raw_hotkey in self.hotkey_bindings.items():
            normalized = self._normalize_hotkey_text(raw_hotkey)
            if not normalized:
                continue
            if normalized in used:
                conflict_count += 1
                self._log(f"[快捷键] 冲突：{action_name} 与 {used[normalized]} 使用同一快捷键 {normalized}")
                continue
            used[normalized] = action_name
            hotkey_map[normalized] = (lambda a=action_name: self._trigger_hotkey_action(a))

        if hotkey_map:
            try:
                self.hotkey_listener = keyboard.GlobalHotKeys(hotkey_map)
                self.hotkey_listener.start()
            except Exception as exc:
                self.hotkey_listener = None
                self.hotkey_status_var.set("快捷键状态：启用失败")
                self._log(f"[快捷键] 启用失败：{exc}")
                if show_message:
                    messagebox.showerror("快捷键错误", str(exc))
                return
        self._update_hotkey_status_text(conflict_count=conflict_count)
        if show_message:
            messagebox.showinfo("提示", "快捷键绑定已更新")

    def _apply_recording_hotkey_mode(self) -> None:
        self._stop_hotkey_listener()
        stop_hotkey = self._normalize_hotkey_text(self.hotkey_bindings.get("停止录制", ""))
        if not stop_hotkey:
            self.hotkey_status_var.set("快捷键状态：录制中（未绑定停止录制热键）")
            self._log("[快捷键] 录制中仅允许停止录制热键，但当前未绑定")
            return
        try:
            self.hotkey_listener = keyboard.GlobalHotKeys({stop_hotkey: lambda: self._trigger_hotkey_action("停止录制")})
            self.hotkey_listener.start()
            self.hotkey_status_var.set(f"快捷键状态：录制中仅启用 停止录制 ({stop_hotkey})")
        except Exception as exc:
            self.hotkey_listener = None
            self.hotkey_status_var.set("快捷键状态：录制中热键启用失败")
            self._log(f"[快捷键] 录制模式热键启用失败：{exc}")

    def _save_hotkey_config(self) -> None:
        payload = {"version": 2, "bindings": self.hotkey_bindings}
        try:
            with open(self.hotkey_config_path, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False, indent=2)
        except Exception as exc:
            self._log(f"[快捷键] 配置保存失败：{exc}")

    def _load_hotkey_config(self) -> None:
        self.hotkey_bindings = {name: "" for name in self.hotkey_action_handlers.keys()}
        if not self.hotkey_config_path.exists():
            return
        try:
            with open(self.hotkey_config_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict) and isinstance(data.get("bindings"), dict):
                bindings = data.get("bindings", {})
                for action_name in self.hotkey_action_handlers.keys():
                    self.hotkey_bindings[action_name] = str(bindings.get(action_name, "")).strip()
                return
            old_hotkey = str(data.get("hotkey", "")).strip()
            old_action = str(data.get("action", "播放脚本")).strip()
            if old_action in self.hotkey_bindings:
                self.hotkey_bindings[old_action] = old_hotkey
        except Exception as exc:
            self._log(f"[快捷键] 配置加载失败：{exc}")

    def _refresh_hotkey_dialog_values(self) -> None:
        for action_name, var in self.hotkey_binding_vars.items():
            value = self.hotkey_bindings.get(action_name, "").strip()
            var.set(value if value else "未绑定")

    def open_hotkey_dialog(self) -> None:
        if self.hotkey_dialog and self.hotkey_dialog.winfo_exists():
            self.hotkey_dialog.focus_force()
            return

        dialog = tk.Toplevel(self.root)
        dialog.title("绑定快捷键")
        dialog.geometry("620x340")
        dialog.transient(self.root)
        dialog.grab_set()
        self.hotkey_dialog = dialog
        self.hotkey_binding_vars = {}
        self.hotkey_capture_tip_var = tk.StringVar(value="提示：点击某一行“录制”后，按下组合键。")

        header = tk.Frame(dialog)
        header.pack(fill=tk.X, padx=12, pady=(12, 6))
        tk.Label(header, text="功能", width=12, anchor="w").grid(row=0, column=0, sticky="w")
        tk.Label(header, text="当前快捷键", width=24, anchor="w").grid(row=0, column=1, sticky="w")

        body = tk.Frame(dialog)
        body.pack(fill=tk.BOTH, expand=True, padx=12, pady=(0, 8))
        for row, action_name in enumerate(self.hotkey_action_handlers.keys()):
            tk.Label(body, text=action_name, width=12, anchor="w").grid(row=row, column=0, padx=(0, 8), pady=4, sticky="w")
            value_var = tk.StringVar()
            self.hotkey_binding_vars[action_name] = value_var
            tk.Label(body, textvariable=value_var, width=24, anchor="w").grid(row=row, column=1, padx=(0, 8), pady=4, sticky="w")
            tk.Button(body, text="录制", width=10, command=lambda a=action_name: self._start_hotkey_capture(a)).grid(row=row, column=2, padx=(0, 6), pady=4)
            tk.Button(body, text="清除", width=10, command=lambda a=action_name: self._clear_action_hotkey(a)).grid(row=row, column=3, padx=(0, 6), pady=4)

        self._refresh_hotkey_dialog_values()
        footer = tk.Frame(dialog)
        footer.pack(fill=tk.X, padx=12, pady=(0, 12))
        tk.Label(footer, textvariable=self.hotkey_capture_tip_var, anchor="w").pack(side=tk.LEFT, fill=tk.X, expand=True)
        tk.Button(footer, text="关闭", width=10, command=self._close_hotkey_dialog).pack(side=tk.RIGHT)
        dialog.protocol("WM_DELETE_WINDOW", self._close_hotkey_dialog)

    def _close_hotkey_dialog(self) -> None:
        self._finish_hotkey_capture(update_tip=False)
        if self.hotkey_dialog and self.hotkey_dialog.winfo_exists():
            self.hotkey_dialog.destroy()
        self.hotkey_dialog = None
        self.hotkey_binding_vars = {}
        self.hotkey_capture_tip_var = None

    def _clear_action_hotkey(self, action_name: str) -> None:
        self.hotkey_bindings[action_name] = ""
        self._save_hotkey_config()
        self._apply_all_hotkeys(show_message=False)
        self._refresh_hotkey_dialog_values()
        self._log(f"[快捷键] 已清除：{action_name}")

    def _start_hotkey_capture(self, action_name: str) -> None:
        if self.hotkey_capture_listener:
            return
        if self.hotkey_listener:
            self.hotkey_capture_paused_bindings = dict(self.hotkey_bindings)
            self._stop_hotkey_listener()
        else:
            self.hotkey_capture_paused_bindings = {}

        self.hotkey_capture_seen_modifiers = set()
        self.hotkey_capture_last_non_modifier = None
        self.hotkey_capture_target_action = action_name
        if self.hotkey_capture_tip_var:
            self.hotkey_capture_tip_var.set(f"正在录制：{action_name}，请按组合键（如 Ctrl+Alt+P）")

        self._log(f"[快捷键] 开始录制：{action_name}")
        self.hotkey_capture_listener = keyboard.Listener(on_press=self._on_hotkey_capture_press, on_release=self._on_hotkey_capture_release)
        self.hotkey_capture_listener.start()

    def _finish_hotkey_capture(self, update_tip: bool = True) -> None:
        if self.hotkey_capture_listener:
            self.hotkey_capture_listener.stop()
            self.hotkey_capture_listener = None
        self.hotkey_capture_seen_modifiers = set()
        self.hotkey_capture_last_non_modifier = None
        self.hotkey_capture_target_action = None
        paused = self.hotkey_capture_paused_bindings
        self.hotkey_capture_paused_bindings = {}
        if paused:
            self._apply_all_hotkeys(show_message=False)
        if update_tip and self.hotkey_capture_tip_var:
            self.hotkey_capture_tip_var.set("提示：点击某一行“录制”后，按下组合键。")

    def _on_hotkey_capture_press(self, key) -> None:
        token = self._key_to_hotkey_token(key)
        if not token:
            return
        if token in {"<ctrl>", "<alt>", "<shift>", "<cmd>"}:
            self.hotkey_capture_seen_modifiers.add(token)
            return
        self.hotkey_capture_last_non_modifier = token

    def _on_hotkey_capture_release(self, key) -> None:
        token = self._key_to_hotkey_token(key)
        if not token or token in {"<ctrl>", "<alt>", "<shift>", "<cmd>"}:
            return
        if self.hotkey_capture_last_non_modifier != token:
            return
        action_name = self.hotkey_capture_target_action
        if not action_name:
            self._finish_hotkey_capture()
            return
        if not self.hotkey_capture_seen_modifiers:
            self.root.after(0, lambda: messagebox.showwarning("提示", "请至少包含一个修饰键（Ctrl/Alt/Shift/Cmd）"))
            self._finish_hotkey_capture()
            return
        ordered_mods = [m for m in ("<ctrl>", "<alt>", "<shift>", "<cmd>") if m in self.hotkey_capture_seen_modifiers]
        hotkey_text = "+".join(ordered_mods + [token])
        self.root.after(0, lambda a=action_name, h=hotkey_text: self._complete_hotkey_bind(a, h))
        self._finish_hotkey_capture()

    def _complete_hotkey_bind(self, action_name: str, hotkey_text: str) -> None:
        self.hotkey_bindings[action_name] = hotkey_text
        self._save_hotkey_config()
        self._apply_all_hotkeys(show_message=False)
        self._refresh_hotkey_dialog_values()
        self._log(f"[快捷键] 已绑定：{action_name} -> {hotkey_text}")

    def _safe_window_title(self, hwnd: int) -> str:
        if not self.is_windows or not hwnd:
            return ""
        length = self.user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return ""
        buff = ctypes.create_unicode_buffer(length + 1)
        self.user32.GetWindowTextW(hwnd, buff, length + 1)
        return buff.value.strip()

    def _get_window_rect(self, hwnd: int):
        if not self.is_windows or not hwnd:
            return None

        class RECT(ctypes.Structure):
            _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long), ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

        rect = RECT()
        if not self.user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return None
        width = max(0, int(rect.right - rect.left))
        height = max(0, int(rect.bottom - rect.top))
        if width <= 0 or height <= 0:
            return None
        return {"left": int(rect.left), "top": int(rect.top), "right": int(rect.right), "bottom": int(rect.bottom), "width": width, "height": height}

    def _find_window_by_title(self, title: str):
        if not self.is_windows or not title:
            return None

        found = {"hwnd": None}
        enum_proc_type = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)

        def _callback(hwnd, _lparam):
            if not self.user32.IsWindowVisible(hwnd):
                return True
            current_title = self._safe_window_title(int(hwnd))
            if current_title == title:
                found["hwnd"] = int(hwnd)
                return False
            return True

        self.user32.EnumWindows(enum_proc_type(_callback), 0)
        return found["hwnd"]

    def _focus_window(self, hwnd: int) -> None:
        if not self.is_windows or not hwnd:
            return
        try:
            self.user32.ShowWindow(hwnd, 5)
            self.user32.SetForegroundWindow(hwnd)
        except Exception:
            return

    def _move_mouse(self, x: int, y: int) -> None:
        tx = int(x)
        ty = int(y)
        moved = False
        if self.is_windows and self.user32:
            try:
                moved = bool(self.user32.SetCursorPos(tx, ty))
            except Exception:
                moved = False
        if not moved:
            self.mouse_controller.position = (tx, ty)

    def _ensure_window_focus(self, binding, retries: int = 8, delay_sec: float = 0.12) -> bool:
        if not self.is_windows:
            return True
        if not isinstance(binding, dict):
            return False

        self._window_rect_for_binding(binding)
        hwnd = int(binding.get("hwnd", 0))
        if not hwnd or not self.user32.IsWindow(hwnd):
            return False

        for _ in range(retries):
            self._focus_window(hwnd)
            time.sleep(delay_sec)
            current = int(self.user32.GetForegroundWindow())
            if current == hwnd:
                return True
        return False

    def bind_foreground_window_delayed(self) -> None:
        if not self.is_windows:
            messagebox.showwarning("提示", "当前仅在 Windows 下支持窗口绑定")
            return
        if self.pending_bind_window:
            return
        self.pending_bind_window = True
        self.window_bind_var.set("窗口绑定：3秒后捕获前台窗口，请切换到目标窗口")
        self._log("[窗口] 3秒后捕获前台窗口，请切换到目标窗口")
        self.root.after(3000, self._capture_foreground_window)

    def _capture_foreground_window(self) -> None:
        self.pending_bind_window = False
        hwnd = int(self.user32.GetForegroundWindow()) if self.is_windows else 0
        if not hwnd:
            self.window_bind_var.set("窗口绑定：捕获失败")
            self._log("[窗口] 捕获失败：未找到前台窗口")
            return
        own_hwnd = int(self.root.winfo_id())
        if hwnd == own_hwnd:
            self.window_bind_var.set("窗口绑定：捕获到当前程序，请重试")
            self._log("[窗口] 捕获到当前程序窗口，请切换后重试")
            return
        title = self._safe_window_title(hwnd)
        rect = self._get_window_rect(hwnd)
        if not rect:
            self.window_bind_var.set("窗口绑定：捕获失败（无有效窗口尺寸）")
            self._log("[窗口] 捕获失败：无有效窗口尺寸")
            return

        self.bound_window = {"hwnd": hwnd, "title": title, "left": rect["left"], "top": rect["top"], "width": rect["width"], "height": rect["height"]}
        self._update_window_binding_label()
        self._log(f"[窗口] 已绑定：{title or '无标题'} ({rect['left']},{rect['top']}) {rect['width']}x{rect['height']}")

    def _update_window_binding_label(self) -> None:
        if not self.use_bound_window_var.get():
            self.window_bind_var.set("窗口绑定：已关闭窗口锚定（使用绝对坐标）")
            return
        if not self.bound_window:
            self.window_bind_var.set("窗口绑定：未绑定")
            return
        title = self.bound_window.get("title") or "无标题"
        self.window_bind_var.set(f"窗口绑定：{title} ({self.bound_window['left']},{self.bound_window['top']}) {self.bound_window['width']}x{self.bound_window['height']}")

    def clear_bound_window(self) -> None:
        self.bound_window = None
        self._update_window_binding_label()
        self._log("[窗口] 已清除绑定")

    def _current_bound_window_rect(self):
        if not self.bound_window:
            return None
        hwnd = int(self.bound_window.get("hwnd", 0))
        if self.is_windows and hwnd and self.user32.IsWindow(hwnd):
            rect = self._get_window_rect(hwnd)
            if rect:
                return rect

        title = self.bound_window.get("title", "")
        found_hwnd = self._find_window_by_title(title)
        if found_hwnd:
            self.bound_window["hwnd"] = int(found_hwnd)
            rect = self._get_window_rect(found_hwnd)
            if rect:
                return rect
        return None

    def _effective_playback_binding(self):
        if self.use_bound_window_var.get() and self.bound_window:
            return self.bound_window
        if self.script_window_binding:
            return self.script_window_binding
        return None

    def _window_rect_for_binding(self, binding):
        if not binding:
            return None
        hwnd = int(binding.get("hwnd", 0)) if isinstance(binding, dict) else 0
        if self.is_windows and hwnd and self.user32.IsWindow(hwnd):
            rect = self._get_window_rect(hwnd)
            if rect:
                return rect
        title = str(binding.get("title", "")) if isinstance(binding, dict) else ""
        found_hwnd = self._find_window_by_title(title)
        if found_hwnd:
            binding["hwnd"] = int(found_hwnd)
            rect = self._get_window_rect(found_hwnd)
            if rect:
                return rect
        return None

    def _event_position_payload(self, x: int, y: int) -> dict:
        payload = {"x": int(x), "y": int(y)}
        if not self.use_bound_window_var.get():
            return payload
        rect = self.record_anchor_rect if self.recording else self._current_bound_window_rect()
        if not rect:
            return payload

        rel_x = int(x) - rect["left"]
        rel_y = int(y) - rect["top"]
        width = max(1, rect["width"])
        height = max(1, rect["height"])
        payload.update({"relative_to_window": True, "rx": rel_x, "ry": rel_y, "nx": rel_x / float(width), "ny": rel_y / float(height)})
        return payload

    def _resolve_event_position(self, event: dict, playback_rect) -> tuple:
        x = int(event.get("x", 0))
        y = int(event.get("y", 0))
        if not playback_rect or not bool(event.get("relative_to_window", False)):
            return x, y

        left = playback_rect["left"]
        top = playback_rect["top"]
        width = max(1, playback_rect["width"])
        height = max(1, playback_rect["height"])
        if "nx" in event and "ny" in event:
            return left + int(round(float(event.get("nx", 0.0)) * width)), top + int(round(float(event.get("ny", 0.0)) * height))
        return left + int(event.get("rx", x - left)), top + int(event.get("ry", y - top))

    def _normalize_key(self, key) -> str:
        if isinstance(key, keyboard.KeyCode) and key.char is not None:
            return f"char:{key.char}"
        return f"special:{str(key)}"

    def _denormalize_key(self, value: str):
        if value.startswith("char:"):
            return value[5:]
        if value.startswith("special:"):
            key_name = value[8:]
            if key_name.startswith("Key."):
                key_name = key_name[4:]
            if hasattr(keyboard.Key, key_name):
                return getattr(keyboard.Key, key_name)
            if key_name.startswith("<") and key_name.endswith(">") and key_name[1:-1].isdigit():
                return keyboard.KeyCode(vk=int(key_name[1:-1]))
        return None

    def start_recording(self) -> None:
        if self.recording or self.pending_record_start:
            return
        if self.playing:
            messagebox.showwarning("提示", "正在播放脚本，无法开始录制")
            return
        self.record_anchor_rect = None
        if self.use_bound_window_var.get():
            if not self.bound_window:
                messagebox.showwarning("提示", "请先绑定目标窗口，再开始录制")
                return
            anchor_rect = self._current_bound_window_rect()
            if not anchor_rect:
                messagebox.showwarning("提示", "无法获取绑定窗口位置，请重新绑定窗口后再录制")
                return
            self.record_anchor_rect = {
                "left": int(anchor_rect["left"]),
                "top": int(anchor_rect["top"]),
                "width": int(anchor_rect["width"]),
                "height": int(anchor_rect["height"]),
            }
            # 录制锚定以开始时窗口位置为准，避免过程中抖动/失焦影响坐标。
            self.bound_window["left"] = self.record_anchor_rect["left"]
            self.bound_window["top"] = self.record_anchor_rect["top"]
            self.bound_window["width"] = self.record_anchor_rect["width"]
            self.bound_window["height"] = self.record_anchor_rect["height"]

        self.events = []
        self.pending_record_start = True
        self._set_record_control_states(started=True, pause_enabled=False)
        self.btn_pause.configure(text="暂停录制")
        self.status_var.set(f"状态：将在 {int(self.record_delay_seconds)} 秒后开始录制")
        self._log(f"[录制] 已进入延迟启动，{self.record_delay_seconds:.0f} 秒后开始")
        self._apply_recording_hotkey_mode()
        self.record_start_timer_id = self.root.after(int(self.record_delay_seconds * 1000), self._begin_recording_now)

    def stop_recording(self) -> None:
        if self.pending_record_start:
            self.pending_record_start = False
            if self.record_start_timer_id is not None:
                self.root.after_cancel(self.record_start_timer_id)
                self.record_start_timer_id = None
            self._set_record_control_states(started=False, pause_enabled=False)
            self.status_var.set("状态：已取消延迟录制")
            self._log("[录制] 已取消（尚未开始正式录制）")
            self._apply_all_hotkeys(show_message=False)
            return

        if not self.recording:
            return
        self.recording = False
        self.recording_paused = False

        if self.mouse_listener:
            self.mouse_listener.stop()
            self.mouse_listener = None
        if self.keyboard_listener:
            self.keyboard_listener.stop()
            self.keyboard_listener = None

        self._set_record_control_states(started=False, pause_enabled=False)
        self.btn_pause.configure(text="暂停录制")
        self.pause_started_at = None
        self.pause_total_duration = 0.0
        self._trim_recorded_events(self.trim_head_seconds)
        self.status_var.set(f"状态：录制完成，共 {len(self.events)} 个事件")
        self._log(f"[录制] 结束，事件总数：{len(self.events)}")
        self.emergency_stop_requested = False
        self.record_anchor_rect = None
        self._apply_all_hotkeys(show_message=False)

    def toggle_record_pause(self) -> None:
        if not self.recording:
            return
        if self.recording_paused:
            self.recording_paused = False
            if self.pause_started_at is not None:
                self.pause_total_duration += (time.perf_counter() - self.pause_started_at)
                self.pause_started_at = None
            self.btn_pause.configure(text="暂停录制")
            self.status_var.set("状态：正在录制（已继续）")
            self._log("[录制] 已继续")
            return
        self.recording_paused = True
        self.pause_started_at = time.perf_counter()
        self.btn_pause.configure(text="继续录制")
        self.status_var.set("状态：录制已暂停")
        self._log("[录制] 已暂停")

    def _append_event(self, event: dict) -> None:
        self.events.append(event)
        if len(self.events) <= 200:
            self._log(json.dumps(event, ensure_ascii=False))

    def _on_mouse_move(self, x: int, y: int) -> None:
        if not self.recording or self.recording_paused:
            return
        if (
            self.stop_corner_enabled
            and not self.emergency_stop_requested
            and int(x) <= self.stop_corner_threshold
            and int(y) <= self.stop_corner_threshold
        ):
            self.emergency_stop_requested = True
            self._log("[录制] 检测到左上角紧急停止，正在停止录制")
            self.root.after(0, self.stop_recording)
            return
        t = self._now_offset()
        if self.last_move_time and (t - self.last_move_time) < self.move_interval:
            return
        if self.last_move_pos:
            dx = abs(x - self.last_move_pos[0])
            dy = abs(y - self.last_move_pos[1])
            if (dx + dy) < self.move_min_distance:
                return

        self.last_move_time = t
        self.last_move_pos = (x, y)
        event = {"time": t, "type": "mouse_move"}
        event.update(self._event_position_payload(x, y))
        self._append_event(event)

    def _on_mouse_click(self, x: int, y: int, button, pressed: bool) -> None:
        if not self.recording or self.recording_paused:
            return
        event = {"time": self._now_offset(), "type": "mouse_click", "button": str(button), "pressed": pressed}
        event.update(self._event_position_payload(x, y))
        self._append_event(event)

    def _on_mouse_scroll(self, x: int, y: int, dx: int, dy: int) -> None:
        if not self.recording or self.recording_paused:
            return
        event = {"time": self._now_offset(), "type": "mouse_scroll", "dx": dx, "dy": dy}
        event.update(self._event_position_payload(x, y))
        self._append_event(event)

    def _on_key_press(self, key) -> None:
        if self.recording and not self.recording_paused:
            self._append_event({"time": self._now_offset(), "type": "key_press", "key": self._normalize_key(key)})

    def _on_key_release(self, key) -> None:
        if self.recording and not self.recording_paused:
            self._append_event({"time": self._now_offset(), "type": "key_release", "key": self._normalize_key(key)})

    def save_script(self) -> None:
        if not self.events:
            messagebox.showwarning("提示", "没有可保存的录制事件")
            return
        path = filedialog.asksaveasfilename(title="保存脚本", defaultextension=".json", filetypes=[("JSON Script", "*.json")])
        if not path:
            return

        payload = {
            "version": 2,
            "created_at": time.time(),
            "events": self.events,
            "window_binding": self.bound_window if self.use_bound_window_var.get() else None,
            "coordinate_mode": "window_relative" if self.use_bound_window_var.get() else "absolute",
        }
        with open(path, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)

        self.current_script_path = Path(path)
        self.info_var.set(f"当前脚本：{self.current_script_path}")
        self._log(f"[文件] 已保存：{path}")

    def load_script(self) -> None:
        path = filedialog.askopenfilename(title="加载脚本", filetypes=[("JSON Script", "*.json")])
        if not path:
            return
        with open(path, "r", encoding="utf-8") as f:
            payload = json.load(f)

        events = payload.get("events", [])
        if not isinstance(events, list) or not events:
            messagebox.showerror("错误", "脚本文件无有效事件")
            return

        self.events = events
        wb = payload.get("window_binding")
        self.script_window_binding = wb if isinstance(wb, dict) else None
        if self.script_window_binding:
            self.bound_window = dict(self.script_window_binding)
            self.use_bound_window_var.set(True)
            self._update_window_binding_label()
            title = self.bound_window.get("title") or "无标题"
            self._log(f"[窗口] 已从脚本恢复绑定：{title}")
        else:
            self._log("[窗口] 脚本未包含窗口绑定信息，使用当前窗口绑定设置")
        self.current_script_path = Path(path)
        self.info_var.set(f"当前脚本：{self.current_script_path}")
        mode = payload.get("coordinate_mode", "absolute")
        self.status_var.set(f"状态：脚本已加载，共 {len(self.events)} 个事件")
        self._log(f"[文件] 已加载：{path}，事件数：{len(self.events)}，坐标模式：{mode}")

    def start_playback(self) -> None:
        if self.playing:
            return
        if self.recording:
            messagebox.showwarning("提示", "正在录制，无法播放")
            return
        if not self.events:
            messagebox.showwarning("提示", "没有可播放脚本，请先录制或加载")
            return

        needs_window_relative = any(bool(e.get("relative_to_window", False)) for e in self.events)
        binding = self._effective_playback_binding()
        if needs_window_relative and not binding:
            messagebox.showwarning("提示", "脚本包含窗口相对坐标，请先绑定目标窗口再播放")
            return

        self.playing = True
        self.stop_playback_flag.clear()
        self.btn_play.configure(state=tk.DISABLED)
        self.btn_stop_play.configure(state=tk.NORMAL)
        self.status_var.set("状态：正在播放")
        self._log("[播放] 开始")
        self.play_thread = threading.Thread(target=self._play_worker, daemon=True)
        self.play_thread.start()

    def stop_playback(self) -> None:
        if self.playing:
            self.stop_playback_flag.set()
            self._log("[播放] 请求停止")

    def _resolve_button(self, button_text: str):
        mapping = {
            "Button.left": mouse.Button.left,
            "Button.right": mouse.Button.right,
            "Button.middle": mouse.Button.middle,
            "Button.x1": mouse.Button.x1,
            "Button.x2": mouse.Button.x2,
        }
        return mapping.get(button_text, mouse.Button.left)

    def _find_first_mouse_target(self, binding) -> Optional[tuple]:
        playback_rect = self._window_rect_for_binding(binding) if binding else None
        for event in self.events:
            et = event.get("type")
            if et in {"mouse_move", "mouse_click", "mouse_scroll"}:
                x, y = self._resolve_event_position(event, playback_rect)
                return int(x), int(y)
        return None

    def _play_worker(self) -> None:
        prev_time = 0.0
        binding = self._effective_playback_binding()
        try:
            if binding:
                if not self._ensure_window_focus(binding):
                    raise RuntimeError("播放前无法将绑定窗口置为前台焦点，请手动激活目标窗口后重试")
                self._log("[播放] 已将绑定窗口切到前台焦点")
            first_mouse_target = self._find_first_mouse_target(binding)
            if first_mouse_target is not None:
                old_pos = self.mouse_controller.position
                self._move_mouse(first_mouse_target[0], first_mouse_target[1])
                new_pos = self.mouse_controller.position
                self._log(f"[播放] 鼠标位置：{old_pos} -> {new_pos}")
                self._log(f"[播放] 鼠标已定位到起始点：{first_mouse_target[0]},{first_mouse_target[1]}")

            for event in self.events:
                if self.stop_playback_flag.is_set():
                    break
                t = float(event.get("time", 0.0))
                sleep_for = max(0.0, t - prev_time)
                prev_time = t
                if sleep_for > 0:
                    time.sleep(sleep_for)
                if self.stop_playback_flag.is_set():
                    break

                playback_rect = self._window_rect_for_binding(binding) if binding else None
                et = event.get("type")
                if et == "mouse_move":
                    if bool(event.get("relative_to_window", False)) and not playback_rect:
                        raise RuntimeError("无法获取绑定窗口当前位置，已停止播放以避免误点击")
                    x, y = self._resolve_event_position(event, playback_rect)
                    self._move_mouse(x, y)
                elif et == "mouse_click":
                    if bool(event.get("relative_to_window", False)) and not playback_rect:
                        raise RuntimeError("无法获取绑定窗口当前位置，已停止播放以避免误点击")
                    x, y = self._resolve_event_position(event, playback_rect)
                    self._move_mouse(x, y)
                    btn = self._resolve_button(event.get("button", "Button.left"))
                    if bool(event.get("pressed", False)):
                        self.mouse_controller.press(btn)
                    else:
                        self.mouse_controller.release(btn)
                elif et == "mouse_scroll":
                    if bool(event.get("relative_to_window", False)) and not playback_rect:
                        raise RuntimeError("无法获取绑定窗口当前位置，已停止播放以避免误点击")
                    x, y = self._resolve_event_position(event, playback_rect)
                    self._move_mouse(x, y)
                    self.mouse_controller.scroll(int(event.get("dx", 0)), int(event.get("dy", 0)))
                elif et == "key_press":
                    key_obj = self._denormalize_key(event.get("key", ""))
                    if key_obj is not None:
                        self.keyboard_controller.press(key_obj)
                elif et == "key_release":
                    key_obj = self._denormalize_key(event.get("key", ""))
                    if key_obj is not None:
                        self.keyboard_controller.release(key_obj)

            if self.stop_playback_flag.is_set():
                self._log("[播放] 已停止")
                self.root.after(0, lambda: self.status_var.set("状态：播放已停止"))
            else:
                self._log("[播放] 已完成")
                self.root.after(0, lambda: self.status_var.set("状态：播放完成"))

        except Exception as exc:
            self._log(f"[错误] 播放失败：{exc}")
            self.root.after(0, lambda: messagebox.showerror("播放错误", str(exc)))
            self.root.after(0, lambda: self.status_var.set("状态：播放异常"))

        finally:
            self.playing = False
            self.stop_playback_flag.clear()
            self.root.after(0, lambda: self.btn_play.configure(state=tk.NORMAL))
            self.root.after(0, lambda: self.btn_stop_play.configure(state=tk.DISABLED))


def main() -> None:
    root = tk.Tk()
    app = MacroApp(root)
    root.protocol("WM_DELETE_WINDOW", lambda: on_close(app, root))
    root.mainloop()


def on_close(app: MacroApp, root: tk.Tk) -> None:
    if app.pending_record_start:
        app.stop_recording()
    if app.recording:
        app.stop_recording()
    if app.playing:
        app.stop_playback()
    app._finish_hotkey_capture(update_tip=False)
    app._stop_hotkey_listener()
    if app.hotkey_dialog and app.hotkey_dialog.winfo_exists():
        app.hotkey_dialog.destroy()
    root.destroy()


if __name__ == "__main__":
    main()
