"""Windows notification-area controls and a review-first Relay command bar."""
from collections import OrderedDict
import ctypes
from ctypes import wintypes
import secrets
from threading import Lock, Thread
from time import monotonic
import webbrowser


_HOTKEYS = {'Ctrl+/': (0x0002, 0xBF), 'Alt+Space': (0x0001, 0x20)}
_TRAY_MESSAGE = 0x8000 + 46
_TASKBAR = 0x0205
_HOTKEY = 0x0312


class Drafts:
    def __init__(self):
        self._lock = Lock()
        self._drafts = OrderedDict()

    def add(self, text):
        key = secrets.token_urlsafe(24)
        with self._lock:
            now = monotonic()
            self._drafts = OrderedDict((token, item) for token, item in self._drafts.items() if item[0] > now)
            if len(self._drafts) >= 8:
                self._drafts.popitem(last=False)
            self._drafts[key] = (now + 120, text)
        return key

    def take(self, key):
        with self._lock:
            deadline, text = self._drafts.pop(key, (0, ''))
        return text if deadline > monotonic() else ''


class _NotifyIcon(ctypes.Structure):
    _fields_ = [('cbSize', wintypes.DWORD), ('hWnd', wintypes.HWND), ('uID', wintypes.UINT),
                ('uFlags', wintypes.UINT), ('uCallbackMessage', wintypes.UINT), ('hIcon', wintypes.HICON),
                ('szTip', wintypes.WCHAR * 128), ('dwState', wintypes.DWORD), ('dwStateMask', wintypes.DWORD),
                ('szInfo', wintypes.WCHAR * 256), ('uVersion', wintypes.UINT), ('szInfoTitle', wintypes.WCHAR * 64),
                ('dwInfoFlags', wintypes.DWORD), ('guidItem', ctypes.c_ubyte * 16), ('hBalloonIcon', wintypes.HICON)]


class _WinTray:
    def __init__(self, root, summon, menu, hotkey):
        self.user = user = ctypes.WinDLL('user32', use_last_error=True)
        user.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                     ctypes.c_int, ctypes.c_int, wintypes.UINT]
        user.SetWindowPos.restype = wintypes.BOOL
        self.shell = ctypes.WinDLL('shell32', use_last_error=True)
        self.shell.Shell_NotifyIconW.argtypes = [wintypes.DWORD, ctypes.POINTER(_NotifyIcon)]
        self.shell.Shell_NotifyIconW.restype = wintypes.BOOL
        user.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
        user.GetAncestor.restype = wintypes.HWND
        user.LoadIconW.argtypes = [wintypes.HINSTANCE, ctypes.c_void_p]
        user.LoadIconW.restype = wintypes.HICON
        user.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
        user.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
        user.CallWindowProcW.argtypes = [ctypes.c_void_p, wintypes.HWND, wintypes.UINT,
                                        wintypes.WPARAM, wintypes.LPARAM]
        user.CallWindowProcW.restype = ctypes.c_ssize_t
        self.hwnd = user.GetAncestor(root.winfo_id(), 2)
        self.root = root
        self.icon = _NotifyIcon(ctypes.sizeof(_NotifyIcon), self.hwnd, 1, 7, _TRAY_MESSAGE,
                                user.LoadIconW(None, 32512), 'Relay')
        self.set_proc = getattr(user, 'SetWindowLongPtrW', None) or user.SetWindowLongW
        self.set_proc.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_void_p]
        self.set_proc.restype = ctypes.c_void_p
        signature = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT,
                                      wintypes.WPARAM, wintypes.LPARAM)

        def window_proc(hwnd, message, wparam, lparam):
            if message == _HOTKEY and wparam == 1:
                root.after_idle(summon)
                return 0
            if message == _TRAY_MESSAGE:
                if lparam == _TASKBAR:
                    point = wintypes.POINT()
                    user.GetCursorPos(ctypes.byref(point))
                    root.after_idle(menu, point.x, point.y)
                elif lparam == 0x0202:
                    root.after_idle(summon)
                return 0
            return user.CallWindowProcW(self.previous, hwnd, message, wparam, lparam)

        self.proc = signature(window_proc)
        self.previous = self.set_proc(self.hwnd, -4, ctypes.cast(self.proc, ctypes.c_void_p))
        if not self.previous:
            raise OSError('Could not start the Windows tray controls.')
        if not self.shell.Shell_NotifyIconW(0, ctypes.byref(self.icon)):
            self.set_proc(self.hwnd, -4, self.previous)
            raise OSError('Windows did not accept the Relay tray icon.')
        modifiers, key = _HOTKEYS[hotkey]
        self.registered = bool(user.RegisterHotKey(self.hwnd, 1, modifiers | 0x4000, key))

    def place(self, x, y):
        self.user.SetWindowPos(self.hwnd, wintypes.HWND(-1), x, y, 0, 0, 0x0011)

    def close(self):
        if self.registered:
            self.user.UnregisterHotKey(self.hwnd, 1)
        self.shell.Shell_NotifyIconW(2, ctypes.byref(self.icon))
        self.set_proc(self.hwnd, -4, self.previous)


def _run(endpoint, drafts, stopping, change_server, hotkey):
    from tkinter import Button, Entry, Frame, Label, Menu, StringVar, Tk
    import window_control as windows
    from live_desktop import command_bar_context

    api = windows.native()  # Set Per-Monitor V2 before creating the first control.
    root = Tk(className='RelayCommandBar')
    root.withdraw()
    root.title('Relay command bar')
    root.overrideredirect(True)
    root.attributes('-topmost', True)
    body = Frame(root, bg='#172132', padx=18, pady=16)
    body.pack(fill='both', expand=True)
    Label(body, text='Relay', font=('Segoe UI Semibold', 15), bg='#172132', fg='#f2f5fb').pack(anchor='w')
    command = StringVar(root)
    status = StringVar(root)
    entry = Entry(body, textvariable=command, font=('Segoe UI', 15), bg='#25354d', fg='#f2f5fb',
                  insertbackground='white', relief='flat', width=48)
    entry.pack(fill='x', pady=(8, 12), ipady=9)
    original = None
    context = ''
    if hotkey not in _HOTKEYS:
        hotkey = 'Ctrl+/'

    def open_relay():
        webbrowser.open(endpoint + '/')

    def close_bar(*_):
        nonlocal context, original
        context = ''
        original = None
        command.set('')
        root.withdraw()

    def forward(*_):
        text = command.get().strip()
        if not text:
            status.set('Type a message to open a Relay draft.')
            return
        if len(text) > 4000:
            status.set('Keep the message under 4,000 characters.')
            return
        payload = text + ('\n\nSelected context from Windows\n' + context if context else '')
        key = drafts.add(payload)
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
                context, has_selection = command_bar_context(api, target)
                status.set('Selection ready for review.' if has_selection else 'Window title ready. No readable selection.')
            except OSError:
                status.set('The original window changed. Open the command bar again.')
            finally:
                root.deiconify()
                root.lift()
                entry.focus_force()

        root.after(120, observe)

    controls = Frame(body, bg='#172132')
    controls.pack(fill='x')
    Button(controls, text='Read active window / selection', command=read_selection).pack(side='left')
    Button(controls, text='Open draft in Relay', command=forward).pack(side='right')
    Label(body, textvariable=status, bg='#172132', fg='#b0bed1', font=('Segoe UI', 10)).pack(anchor='w', pady=(10, 0))
    root.bind('<Return>', forward)
    root.bind('<Escape>', close_bar)
    root.update_idletasks()

    def menu_at(x, y):
        menu.tk_popup(x, y)

    def show_status():
        if root.state() == 'withdrawn':
            summon()
        shortcut = hotkey if tray.registered else 'shortcut unavailable; use the tray icon'
        status.set('Relay is running · ' + shortcut)

    def change(restart):
        message = change_server(restart)
        if message:
            if root.state() == 'withdrawn':
                summon()
            status.set(message)

    menu = Menu(root, tearoff=False)
    menu.add_command(label='Status', command=show_status)
    menu.add_command(label='Open Relay', command=open_relay)
    menu.add_separator()
    menu.add_command(label='Restart Relay', command=lambda: change(True))
    menu.add_command(label='Quit', command=lambda: change(False))
    tray = None
    try:
        tray = _WinTray(root, summon, menu_at, hotkey)

        def poll():
            if stopping.is_set():
                root.quit()
            else:
                root.after(180, poll)

        root.after(180, poll)
        root.mainloop()
    finally:
        if tray:
            tray.close()
        root.destroy()


def start(endpoint, drafts, stopping, change_server, hotkey):
    def run():
        try:
            _run(endpoint, drafts, stopping, change_server, hotkey)
        except Exception:
            # An absent desktop, missing Tk or unavailable tray cannot stop Relay.
            print('Relay command bar is unavailable. The browser workspace still works.')

    worker = Thread(target=run, name='Relay Windows tray', daemon=True)
    worker.start()
    return worker
