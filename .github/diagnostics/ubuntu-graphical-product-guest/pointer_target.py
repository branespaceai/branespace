"""Read the actual X11 input chain at the pointer. No focus or window mutation."""
import ctypes as C
lib=C.CDLL('libX11.so.6');win=C.c_ulong;integer=C.c_int;mask=C.c_uint
lib.XOpenDisplay.argtypes=[C.c_char_p];lib.XOpenDisplay.restype=C.c_void_p
lib.XDefaultRootWindow.argtypes=[C.c_void_p];lib.XDefaultRootWindow.restype=win
lib.XCloseDisplay.argtypes=[C.c_void_p];lib.XCloseDisplay.restype=integer
lib.XQueryPointer.argtypes=[C.c_void_p,win,C.POINTER(win),C.POINTER(win),C.POINTER(integer),C.POINTER(integer),C.POINTER(integer),C.POINTER(integer),C.POINTER(mask)];lib.XQueryPointer.restype=integer

def current():
    display=lib.XOpenDisplay(None)
    if not display:return ()
    try:
        out=[];node=lib.XDefaultRootWindow(display)
        for _ in range(32):
            if not node or node in out:break
            out.append(node);root=win();child=win();x=integer();y=integer();dx=integer();dy=integer();flags=mask()
            if not lib.XQueryPointer(display,node,C.byref(root),C.byref(child),C.byref(x),C.byref(y),C.byref(dx),C.byref(dy),C.byref(flags)):break
            node=child.value
        return tuple(out)
    finally:lib.XCloseDisplay(display)
