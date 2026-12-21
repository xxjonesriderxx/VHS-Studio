"""Cancel delayed callbacks owned by one closing widget subtree only."""
from tkinter import TclError


def center_dialog(window, parent):
    """Use physical window bounds, including decorations and the owner's monitor."""
    import sys
    if sys.platform == 'win32':
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        user32.GetAncestor.argtypes = [wintypes.HWND,wintypes.UINT]
        user32.GetAncestor.restype = wintypes.HWND
        user32.MonitorFromWindow.argtypes = [wintypes.HWND,wintypes.DWORD]
        user32.MonitorFromWindow.restype = wintypes.HANDLE
        user32.GetWindowRect.argtypes = [wintypes.HWND,ctypes.POINTER(wintypes.RECT)]
        user32.SetWindowPos.argtypes = [wintypes.HWND,wintypes.HWND,ctypes.c_int,ctypes.c_int,
                                       ctypes.c_int,ctypes.c_int,wintypes.UINT]
        class MonitorInfo(ctypes.Structure):
            _fields_ = [('cbSize',wintypes.DWORD),('monitor',wintypes.RECT),
                        ('work',wintypes.RECT),('flags',wintypes.DWORD)]
        owner = user32.GetAncestor(parent.winfo_id(),2)
        handle = user32.GetAncestor(window.winfo_id(),2)
        area = MonitorInfo();area.cbSize=ctypes.sizeof(area)
        bounds,child = wintypes.RECT(),wintypes.RECT()
        user32.GetMonitorInfoW.argtypes = [wintypes.HANDLE,ctypes.POINTER(MonitorInfo)]
        if not (user32.GetMonitorInfoW(user32.MonitorFromWindow(owner,2),ctypes.byref(area))
                and user32.GetWindowRect(owner,ctypes.byref(bounds))
                and user32.GetWindowRect(handle,ctypes.byref(child))):
            return
        width = min(child.right-child.left,area.work.right-area.work.left)
        height = min(child.bottom-child.top,area.work.bottom-area.work.top)
        x = max(area.work.left,min((bounds.left+bounds.right-width)//2,area.work.right-width))
        y = max(area.work.top,min((bounds.top+bounds.bottom-height)//2,area.work.bottom-height))
        user32.SetWindowPos(handle,0,x,y,width,height,0x14)  # Keep stacking and focus.
    else:
        x=max(0,min(parent.winfo_rootx()+(parent.winfo_width()-window.winfo_width())//2,
                    window.winfo_screenwidth()-window.winfo_width()))
        y=max(0,min(parent.winfo_rooty()+(parent.winfo_height()-window.winfo_height())//2,
                    window.winfo_screenheight()-window.winfo_height()))
        window.geometry(f'+{x}+{y}')


def dark_title_bar(window):
    import sys
    if sys.platform != 'win32' or window.overrideredirect():
        return
    import ctypes
    from ctypes import wintypes

    get_ancestor = ctypes.windll.user32.GetAncestor
    get_ancestor.argtypes = [wintypes.HWND,wintypes.UINT]
    get_ancestor.restype = wintypes.HWND
    handle = get_ancestor(window.winfo_id(),2)
    set_attribute = ctypes.windll.dwmapi.DwmSetWindowAttribute
    set_attribute.argtypes = [wintypes.HWND,wintypes.DWORD,ctypes.c_void_p,wintypes.DWORD]
    dark = wintypes.BOOL(True)
    # Tk can create a new native frame when a dialog is made transient.
    if set_attribute(handle,20,ctypes.byref(dark),ctypes.sizeof(dark)):
        set_attribute(handle,19,ctypes.byref(dark),ctypes.sizeof(dark))  # Older Windows 10 builds.


def place_dialog(window):
    """Initial placement for every dialog, including subclasses."""
    if getattr(window,'_vhs_placed',False) or window.overrideredirect():
        return
    window._vhs_placed=True
    parent=window.master.winfo_toplevel()
    if not getattr(window,'_vhs_keep_position',False):
        center_dialog(window,parent)


def cancel_widget_timers(widget):
    """Include child-library callbacks without touching another window's timers.

    CustomTkinter textboxes schedule recurring anonymous scrollbar callbacks.
    Cancel Tcl timers directly: child.destroy() still owns deletion of its
    registered commands, so after_cancel() on the parent would delete twice.
    """
    commands = set()
    pending = [widget]
    try:
        while pending:
            child = pending.pop()
            commands.update(getattr(child, '_tclCommands', None) or ())
            pending.extend(child.winfo_children())
        for token in widget.tk.call('after', 'info'):
            script = widget.tk.call('after', 'info', token)[0]
            parts = widget.tk.splitlist(script)
            if parts and parts[0] in commands:
                widget.tk.call('after', 'cancel', token)
    except TclError:
        pass


def protect_window(window):
    """Give an app-created dialog a safe normal close and parent-close path."""
    original=window.destroy
    def destroy():
        cancel_widget_timers(window)
        original()
    window.destroy=destroy
    window.protocol('WM_DELETE_WINDOW',destroy)
    return window
