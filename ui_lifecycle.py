"""Cancel delayed callbacks owned by one closing widget subtree only."""
from tkinter import TclError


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
