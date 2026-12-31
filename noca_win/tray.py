"""Windows notification-area controls and a review-first Relay command bar."""
from collections import OrderedDict
import ctypes
from ctypes import wintypes
import json
from pathlib import Path
import secrets
import subprocess
import sys
from queue import Empty, SimpleQueue
from threading import Event, Lock, Thread
from time import monotonic
import webbrowser

import spotlight_bar as spotlight

_HOTKEYS = spotlight.HOTKEYS
_TRAY_MESSAGE = 0x8000 + 46
_HOTKEY = 0x0312
_ICON_ID = 1
_WINDOW_CLASS = 'RelayNotificationWindow'
_MENU_ITEMS = (
    ('status', 'Status'), ('open', 'Open Relay'), ('code', 'Show connection code'),
    (None, ''), ('restart', 'Restart Relay'), ('quit', 'Quit'),
)


class Drafts:
    def __init__(self):
        self._lock = Lock()
        self._drafts = OrderedDict()

    def add(self, text, capture=b""):
        key = secrets.token_urlsafe(24)
        with self._lock:
            now = monotonic()
            self._drafts = OrderedDict((token, item) for token, item in self._drafts.items() if item[0] > now)
            if len(self._drafts) >= 8:
                self._drafts.popitem(last=False)
            self._drafts[key] = (now + 120, text, capture)
        return key

    def take(self, key):
        return self.take_entry(key)[0]

    def take_entry(self, key):
        with self._lock:
            deadline, text, capture = self._drafts.pop(key, (0, '', b""))
        return (text, capture) if deadline > monotonic() else ('', b"")


class _NotifyIcon(ctypes.Structure):
    _fields_ = [('cbSize', wintypes.DWORD), ('hWnd', wintypes.HWND), ('uID', wintypes.UINT),
                ('uFlags', wintypes.UINT), ('uCallbackMessage', wintypes.UINT), ('hIcon', wintypes.HICON),
                ('szTip', wintypes.WCHAR * 128), ('dwState', wintypes.DWORD), ('dwStateMask', wintypes.DWORD),
                ('szInfo', wintypes.WCHAR * 256), ('uVersion', wintypes.UINT), ('szInfoTitle', wintypes.WCHAR * 64),
                ('dwInfoFlags', wintypes.DWORD), ('guidItem', ctypes.c_ubyte * 16), ('hBalloonIcon', wintypes.HICON)]


class _NotificationWindowClass(ctypes.Structure):
    _fields_ = [('style', wintypes.UINT), ('procedure', ctypes.c_void_p),
                ('class_extra', ctypes.c_int), ('window_extra', ctypes.c_int),
                ('instance', wintypes.HINSTANCE), ('icon', wintypes.HICON),
                ('cursor', wintypes.HANDLE), ('background', wintypes.HBRUSH),
                ('menu', wintypes.LPCWSTR), ('name', wintypes.LPCWSTR)]


class _NotificationId(ctypes.Structure):
    _fields_ = [('size', wintypes.DWORD), ('window', wintypes.HWND), ('id', wintypes.UINT),
                ('guid', ctypes.c_ubyte * 16)]


def _notification_action(wparam, lparam, versioned):
    if versioned:
        if (lparam >> 16) & 0xffff != _ICON_ID:
            return None
        event = lparam & 0xffff
        if event == 0x007B:  # WM_CONTEXTMENU
            return 'menu'
        if event in (0x0400, 0x0401):  # NIN_SELECT, NIN_KEYSELECT
            return 'summon'
        return None
    if wparam == _ICON_ID:
        if lparam == 0x0205:  # WM_RBUTTONUP
            return 'menu'
        if lparam == 0x0202:  # WM_LBUTTONUP
            return 'summon'
    return None


class _WinTray:
    def __init__(self, root, hotkey, full):
        self.user = user = ctypes.WinDLL('user32', use_last_error=True)
        self.shell = ctypes.WinDLL('shell32', use_last_error=True)
        self.kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        self.kernel.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
        self.kernel.GetModuleHandleW.restype = wintypes.HINSTANCE
        self.shell.Shell_NotifyIconGetRect.argtypes = [ctypes.POINTER(_NotificationId), ctypes.POINTER(wintypes.RECT)]
        self.shell.Shell_NotifyIconGetRect.restype = ctypes.c_long
        self.shell.Shell_NotifyIconW.argtypes = [wintypes.DWORD, ctypes.POINTER(_NotifyIcon)]
        self.shell.Shell_NotifyIconW.restype = wintypes.BOOL
        user.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
        user.GetAncestor.restype = wintypes.HWND
        user.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                     ctypes.c_int, ctypes.c_int, wintypes.UINT]
        user.SetWindowPos.restype = wintypes.BOOL
        user.LoadIconW.argtypes = [wintypes.HINSTANCE, ctypes.c_void_p]
        user.LoadIconW.restype = wintypes.HICON
        user.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT,
                                    ctypes.c_int, ctypes.c_int, wintypes.UINT]
        user.LoadImageW.restype = wintypes.HANDLE
        user.DestroyIcon.argtypes = [wintypes.HICON]
        user.RegisterClassW.argtypes = [ctypes.POINTER(_NotificationWindowClass)]
        user.RegisterClassW.restype = wintypes.WORD
        user.UnregisterClassW.argtypes = [wintypes.LPCWSTR, wintypes.HINSTANCE]
        user.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        user.DefWindowProcW.restype = ctypes.c_ssize_t
        user.CreatePopupMenu.restype = wintypes.HMENU
        user.AppendMenuW.argtypes = [wintypes.HMENU, wintypes.UINT, ctypes.c_size_t, wintypes.LPCWSTR]
        user.DestroyMenu.argtypes = [wintypes.HMENU]
        user.SetForegroundWindow.argtypes = [wintypes.HWND]
        user.TrackPopupMenu.argtypes = [wintypes.HMENU, wintypes.UINT, ctypes.c_int, ctypes.c_int,
                                        ctypes.c_int, wintypes.HWND, ctypes.c_void_p]
        user.TrackPopupMenu.restype = wintypes.UINT
        user.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
                                        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                        wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, ctypes.c_void_p]
        user.CreateWindowExW.restype = wintypes.HWND
        user.DestroyWindow.argtypes = [wintypes.HWND]
        user.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
        user.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
        user.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        user.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
        user.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
        user.DispatchMessageW.restype = ctypes.c_ssize_t
        self.panel = user.GetAncestor(root.winfo_id(), 2)
        self.hotkey = hotkey
        self.items = _MENU_ITEMS if full else _MENU_ITEMS[1:3]
        self.events = SimpleQueue()
        self.ready = Event()
        self.exiting = Event()
        self.window = None
        self.registered = False
        self.worker = Thread(target=self._messages, name='Relay notification messages', daemon=True)
        self.worker.start()
        if not self.ready.wait(2) or not self.window:
            self.close()
            raise OSError('Windows did not accept the Relay tray icon.')

    def _menu(self, hwnd):
        user = self.user
        menu = user.CreatePopupMenu()
        if not menu:
            return
        try:
            for command, (action, label) in enumerate(self.items, 1):
                if not user.AppendMenuW(menu, 0 if action else 0x0800, command, label):
                    return
            point = wintypes.POINT()
            user.GetCursorPos(ctypes.byref(point))
            icon = _NotificationId(ctypes.sizeof(_NotificationId), hwnd, _ICON_ID)
            bounds = wintypes.RECT()
            if self.shell.Shell_NotifyIconGetRect(ctypes.byref(icon), ctypes.byref(bounds)) == 0:
                point.x, point.y = bounds.left, bounds.bottom
            # The notification owner must be foreground while the native menu tracks input.
            user.SetForegroundWindow(hwnd)
            selection = user.TrackPopupMenu(menu, 0x0182, point.x, point.y, 0, hwnd, None)
            user.PostMessageW(hwnd, 0, 0, 0)  # Finish the shell menu's foreground activation.
            if 1 <= selection <= len(self.items):
                action, _ = self.items[selection-1]
                if action:
                    self.events.put(action)
        finally:
            user.DestroyMenu(menu)

    def _messages(self):
        user = self.user
        instance = self.kernel.GetModuleHandleW(None)
        callback = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT,
                                      wintypes.WPARAM, wintypes.LPARAM)
        versioned = False

        @callback
        def procedure(hwnd, message, wparam, lparam):
            # Explorer can send notifications directly to the WndProc rather than post them.
            if message == _TRAY_MESSAGE:
                action = _notification_action(wparam, lparam, versioned)
                if action == 'menu':
                    self._menu(hwnd)
                elif action:
                    self.events.put(action)
                return 0
            if message == _HOTKEY and wparam == 1:
                self.events.put('summon')
                return 0
            return user.DefWindowProcW(hwnd, message, wparam, lparam)

        window_class = _NotificationWindowClass(
            procedure=ctypes.cast(procedure, ctypes.c_void_p), instance=instance, name=_WINDOW_CLASS)
        if not user.RegisterClassW(ctypes.byref(window_class)):
            self.ready.set()
            return
        hwnd = None
        owned_icon = None
        added = False
        try:
            hwnd = user.CreateWindowExW(0, _WINDOW_CLASS, 'Relay notification icon', 0,
                                        0, 0, 0, 0, None, None, instance, None)
            if not hwnd:
                return
            asset = Path(__file__).resolve().parents[1] / 'web' / 'relay.ico'
            owned_icon = user.LoadImageW(None, str(asset), 1, user.GetSystemMetrics(49),
                                         user.GetSystemMetrics(50), 0x0010)
            icon = _NotifyIcon(ctypes.sizeof(_NotifyIcon), hwnd, _ICON_ID, 0x87, _TRAY_MESSAGE,
                               owned_icon or user.LoadIconW(None, 32512), 'Relay')
            if not self.shell.Shell_NotifyIconW(0, ctypes.byref(icon)):
                return
            added = True
            icon.uVersion = 4
            versioned = bool(self.shell.Shell_NotifyIconW(4, ctypes.byref(icon)))
            if self.hotkey:
                modifiers, key = _HOTKEYS[self.hotkey]
                self.registered = bool(user.RegisterHotKey(hwnd, 1, modifiers | 0x4000, key))
            self.window = hwnd
            self.ready.set()
            msg = wintypes.MSG()
            while not self.exiting.is_set() and user.GetMessageW(ctypes.byref(msg), hwnd, 0, 0) > 0:
                if msg.message == 0x0010:
                    break
                user.DispatchMessageW(ctypes.byref(msg))
        finally:
            if self.registered:
                user.UnregisterHotKey(hwnd, 1)
            if added:
                self.shell.Shell_NotifyIconW(2, ctypes.byref(icon))
            if hwnd:
                user.DestroyWindow(hwnd)
            if owned_icon:
                user.DestroyIcon(owned_icon)
            user.UnregisterClassW(_WINDOW_CLASS, instance)
            self.window = None
            self.ready.set()

    def place(self, x, y):
        self.user.SetWindowPos(self.panel, wintypes.HWND(-1), x, y, 0, 0, 0x0011)

    def close(self):
        self.exiting.set()
        if self.window:
            self.user.PostMessageW(self.window, 0x001F, 0, 0)  # Cancel an open native menu.
            self.user.PostMessageW(self.window, 0x0010, 0, 0)
        self.worker.join(2)


def _connection_dialog(root, read_code):
    from tkinter import Button, Frame, Label, StringVar, TclError, Toplevel

    dialog = None

    def close(*_):
        nonlocal dialog
        dialog.destroy()
        dialog = None

    def show():
        nonlocal dialog
        if dialog:
            dialog.deiconify()
            dialog.lift()
            dialog.focus_force()
            return
        code = read_code()
        dialog = Toplevel(root)
        dialog.withdraw()
        dialog.title('Relay connection code')
        dialog.resizable(False, False)
        dialog.attributes('-topmost', True)
        dialog.protocol('WM_DELETE_WINDOW', close)
        dialog.bind('<Escape>', close)
        body = Frame(dialog, padx=20, pady=16)
        body.pack(fill='both', expand=True)
        Label(body, text='PC unlock code', font=('Segoe UI Semibold', 14)).pack(anchor='w')
        status = StringVar(dialog)
        if code:
            Label(body, text=code, font=('Consolas', 24)).pack(anchor='w', pady=(6, 4))
            Label(body, text='Use this code in Relay on this PC. Keep it private.').pack(anchor='w')
        else:
            status.set('The code is unavailable. Close this dialog and try again.')
        Label(body, textvariable=status).pack(anchor='w')
        controls = Frame(body)
        controls.pack(anchor='w', pady=(8, 0))

        def copy():
            try:
                dialog.clipboard_clear()
                dialog.clipboard_append(code)
            except TclError:
                status.set('Could not copy the code. Try again or enter it manually.')
            else:
                status.set('Copied to clipboard.')

        primary = Button(controls, text='Copy code', command=copy, padx=12) if code else None
        if primary:
            primary.pack(side='left', padx=(0, 8))
        dismiss = Button(controls, text='Close', command=close, padx=12)
        dismiss.pack(side='left')
        dialog.deiconify()
        dialog.lift()
        (primary or dismiss).focus_force()

    return show


def _run(endpoint, drafts, stopping, change_server, hotkey, read_code, mode='full'):
    from tkinter import Button, Entry, Frame, Label, StringVar, TclError, Tk
    import window_control as windows

    api = windows.native()  # Set Per-Monitor V2 before creating the first control.
    root = Tk(className='RelayCommandBar')
    root.withdraw()
    root.title('Relay Spotlight')
    show_connection_code = _connection_dialog(root, read_code)
    root.attributes('-topmost', True)
    body = Frame(root, bg='#172132', padx=18, pady=16)
    body.pack(fill='both', expand=True)
    Label(body, text='Relay Spotlight', font=('Segoe UI Semibold', 15), bg='#172132', fg='#f2f5fb').pack(anchor='w')
    command = StringVar(root)
    status = StringVar(root)
    entry = Entry(body, textvariable=command, font=('Segoe UI', 15), bg='#25354d', fg='#f2f5fb',
                  insertbackground='white', relief='flat', width=48)
    entry.pack(fill='x', pady=(8, 12), ipady=9)
    original = None
    context = ''
    captured = b""
    hotkey = spotlight.hotkey(hotkey)

    def open_relay():
        webbrowser.open(endpoint + '/')

    def close_bar(*_):
        nonlocal context, original, captured
        context = ''
        captured = b""
        original = None
        command.set('')
        root.withdraw()

    def forward(*_):
        try:
            payload = spotlight.draft_text(command.get(), context, captured=bool(captured))
        except ValueError as exc:
            status.set(str(exc))
            return
        key = drafts.add(payload, captured)
        if not key:
            status.set('Relay could not open the draft. Try again when Relay is ready.')
            return
        close_bar()
        webbrowser.open(endpoint + '/#trayDraft=' + key)

    def summon():
        nonlocal original
        if root.state() != 'withdrawn':
            close_bar()
            return
        handle = api.active_root_handle()
        snapshot = api.window_snapshot(handle) if handle else None
        original = windows.target(snapshot)
        root.update_idletasks()
        width, height = root.winfo_reqwidth(), root.winfo_reqheight()
        root.geometry(f'{width}x{height}')
        root.deiconify()
        displays = api.screen_geometry().displays
        center = ((snapshot.bounds.x + snapshot.bounds.width // 2, snapshot.bounds.y + snapshot.bounds.height // 2)
                  if snapshot else None)
        primary = next((display for display in displays if display.primary), displays[0])
        monitor = next((display for display in displays if center and display.bounds.contains(*center)), primary)
        bounds = monitor.bounds
        tray.place(bounds.x + max(0, (bounds.width - width) // 2), bounds.y + bounds.height // 5)
        root.lift()
        entry.focus_force()
        status.set('Press Enter to review in Relay. Esc closes the bar.')

    def read_selection():
        nonlocal context
        context = ''
        if original is None:
            status.set('No supported application window was active.')
            return
        target = original
        root.withdraw()

        def observe():
            nonlocal context
            try:
                context, has_selection = windows.command_bar_context(api, target)
                status.set('Selection ready for review.' if has_selection else 'Window title ready. No readable selection.')
            except OSError:
                status.set('The original window changed. Open the command bar again.')
            finally:
                root.deiconify()
                root.lift()
                entry.focus_force()

        root.after(120, observe)

    def quick(kind):
        command.set(spotlight.QUICK_DRAFTS[kind])
        entry.focus_force()

    def clipboard(summarize):
        nonlocal context
        try:
            text = spotlight.clipboard_text(root.clipboard_get())
        except (TclError, ValueError) as exc:
            status.set(str(exc) if isinstance(exc, ValueError) else 'The Windows clipboard has no plain text.')
            return
        if summarize:
            context = text
            quick('clipboard')
        else:
            entry.insert('insert', text)
            entry.focus_force()
        status.set('Review the clipboard text in Relay before sending.')

    def capture_active():
        nonlocal captured
        captured = b""
        if original is None:
            status.set('No supported application window was active.')
            return
        target = original
        root.withdraw()

        def observe():
            nonlocal captured
            try:
                captured = spotlight.capture_window(api, target)
                if not command.get().strip():
                    quick('capture')
                status.set('Window captured. Review it in Relay before sending.')
            except (OSError, ValueError):
                status.set('Could not capture the original window. Open Spotlight again.')
            finally:
                root.deiconify()
                root.lift()
                entry.focus_force()

        root.after(120, observe)

    controls = Frame(body, bg='#172132')
    controls.pack(fill='x')
    for column, (label, action) in enumerate((
        ('Capture window', capture_active), ('Read selection', read_selection),
        ('Summarize clipboard', lambda: clipboard(True)), ('Paste', lambda: clipboard(False)),
        ('Bambu status', lambda: quick('printer')), ('Google Home status', lambda: quick('home')),
    )):
        Button(controls, text=label, command=action).grid(row=column//3, column=column%3,
                                                        sticky='ew', padx=3, pady=3)
    for column in range(3):
        controls.columnconfigure(column, weight=1)
    Button(body, text='Open in Relay', command=forward).pack(anchor='e', pady=(8, 0))
    Label(body, textvariable=status, bg='#172132', fg='#b0bed1', font=('Segoe UI', 10)).pack(anchor='w', pady=(10, 0))
    root.bind('<Return>', forward)
    root.bind('<Escape>', close_bar)
    root.protocol('WM_DELETE_WINDOW', close_bar)
    root.update_idletasks()

    def show_status():
        if root.state() == 'withdrawn':
            summon()
        shortcut = hotkey if tray.registered else 'shortcut unavailable; use the tray icon'
        status.set('Relay is running Â· ' + shortcut)

    def change(restart):
        message = change_server(restart)
        if message:
            if root.state() == 'withdrawn':
                summon()
            status.set(message)

    if mode == 'full':
        Button(body, text='Show connection code', command=show_connection_code).pack(anchor='w', pady=(6, 0))
    actions = {'status': show_status, 'open': open_relay, 'code': show_connection_code,
               'restart': lambda: change(True), 'quit': lambda: change(False),
               'summon': summon if mode == 'full' else show_connection_code}
    tray = None
    try:
        if mode != 'window':
            try:
                tray = _WinTray(root, hotkey if mode == 'full' else None, mode == 'full')
            except OSError:
                pass
        if tray is None:
            # Keep a taskbar entry for sign-in if the notification icon is disabled or unavailable.
            root.title('Relay sign-in')
            body.destroy()
            root.unbind('<Return>')
            root.unbind('<Escape>')
            root.protocol('WM_DELETE_WINDOW', root.iconify)
            root.attributes('-topmost', False)
            Button(root, text='Show connection code', command=show_connection_code,
                   padx=22, pady=12).pack(padx=18, pady=16)
            root.deiconify()

        def poll():
            if stopping.is_set():
                root.quit()
                return
            if tray:
                try:
                    action = tray.events.get_nowait()
                except Empty:
                    pass
                else:
                    actions[action]()
            root.after(75, poll)

        root.after(75, poll)
        root.mainloop()
    finally:
        if tray:
            tray.close()
        root.destroy()


def start(endpoint, drafts, stopping, change_server, hotkey, read_code, *, mode='full'):
    """Keep native UI faults outside the process that owns chats and model jobs."""
    def run():
        try:
            with subprocess.Popen([sys.executable, '-E', '-s', '-B', '-u', '-m', 'noca_win.tray',
                                   endpoint, hotkey, mode],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  text=True, encoding='utf-8', creationflags=subprocess.CREATE_NO_WINDOW) as child:
                pipe_lock = Lock()

                def disconnect():
                    stopping.wait()
                    with pipe_lock:
                        child.stdin.close()

                Thread(target=disconnect, name='Relay tray shutdown', daemon=True).start()
                for raw in child.stdout:
                    if len(raw) > spotlight.MAX_DRAFT_MESSAGE:
                        break
                    try:
                        message = json.loads(raw)
                    except ValueError:
                        break
                    if not isinstance(message, dict) or stopping.is_set():
                        break
                    request_id = message.get('id')
                    if type(request_id) is not int:
                        break
                    operation = message.get('operation')
                    if operation == 'connection_code' and message.keys() == {'id', 'operation'}:
                        answer = read_code()
                    elif (mode == 'full' and operation == 'draft' and isinstance(message.get('draft'), str)
                          and len(message['draft']) <= 7000):
                        try:
                            answer = drafts.add(message['draft'], spotlight.capture_bytes(message.get('capture', '')))
                        except ValueError:
                            answer = ''
                    elif mode == 'full' and operation in ('restart', 'quit'):
                        answer = change_server(operation == 'restart')
                    else:
                        break
                    with pipe_lock:
                        if child.stdin.closed:
                            break
                        child.stdin.write(json.dumps({'id': request_id, 'answer': answer}) + '\n')
                        child.stdin.flush()
                with pipe_lock:
                    child.stdin.close()
                try:
                    child.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    child.terminate()
                if child.poll() and not stopping.is_set():
                    print('Relay command bar closed. The browser workspace still works.')
        except (OSError, ValueError):
            print('Relay command bar is unavailable. The browser workspace still works.')

    worker = Thread(target=run, name='Relay tray process', daemon=True)
    worker.start()
    return worker


class _TrayLink:
    def __init__(self, stopping):
        self.stopping = stopping
        self.responses = SimpleQueue()
        self.request_id = 0
        Thread(target=self._read, name='Relay tray replies', daemon=True).start()

    def _read(self):
        try:
            for line in sys.stdin:
                self.responses.put(json.loads(line))
        finally:
            self.stopping.set()

    def request(self, operation, **data):
        if self.stopping.is_set():
            return ''
        self.request_id += 1
        print(json.dumps(dict(id=self.request_id, operation=operation, **data), ensure_ascii=False), flush=True)
        deadline = monotonic() + 2
        while (remaining := deadline - monotonic()) > 0:
            try:
                response = self.responses.get(timeout=remaining)
            except Empty:
                break
            if isinstance(response, dict) and response.get('id') == self.request_id:
                return response.get('answer', '')
        return ''

    def add(self, draft, capture=b""):
        return self.request('draft', draft=draft, capture=spotlight.capture_message(capture))

    def connection_code(self):
        code = self.request('connection_code')
        return code if isinstance(code, str) and len(code) == 10 and code.isascii() and code.isdecimal() else ''

    def change_server(self, restart):
        return self.request('restart' if restart else 'quit')


if __name__ == '__main__':
    sys.stdin.reconfigure(encoding='utf-8')
    sys.stdout.reconfigure(encoding='utf-8')
    stopping = Event()
    link = _TrayLink(stopping)
    _run(sys.argv[1], link, stopping, link.change_server, sys.argv[2], link.connection_code, sys.argv[3])
