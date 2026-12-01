"""Read literal public Tk control labels and on-screen geometry on the isolated X11 display."""
import os,pathlib,tkinter
from tkinter import TclError

class InstalledGeometry:
    def __init__(self,owner=None):
        self.owner=owner or self.packaged_owner
        self.root=None
        self.matches={}

    @staticmethod
    def packaged_owner(pid):
        proc=pathlib.Path('/proc')/str(pid)
        try:
            return proc.stat().st_uid==os.getuid() and pathlib.Path(os.readlink(proc/'exe'))==pathlib.Path('/opt/branespace/runtime/bin/python3.14') and b'/opt/branespace/desktop/desktop_ui.py' in (proc/'cmdline').read_bytes().split(b'\0')
        except OSError:return False

    def controls(self,title,label,button):
        if self.root is None:
            self.root=tkinter.Tk(className='BraneObserver');self.root.withdraw()
        root=self.root;root.update_idletasks();out=[]
        # PID, brand/WM identity, native label, visibility, enabled state and
        # geometry are the only information read. Gestures use normal X input.
        for interp in root.tk.splitlist(root.tk.call('winfo','interps')):
            if str(interp)==str(root.tk.call('tk','appname')):continue
            def read(*query):return root.tk.call('send',interp,root.tk.call('list',*query))
            try:
                if not self.owner(int(read('pid'))) or str(read('winfo','class','.')).casefold()!='branespace':continue
                family=['.'];visited=set()
                while family and len(visited)<256:
                    path=family.pop(0)
                    if path in visited:continue
                    visited.add(path);family.extend(str(x) for x in root.tk.splitlist(read('winfo','children',path)))
                    cls=str(read('winfo','class',path));classes=('Button','TButton') if button else ('Label','TLabel','Button','TButton')
                    if cls not in classes or not int(read('winfo','viewable',path)):continue
                    if str(read(path,'cget','-text')).strip().rstrip('…')!=label:continue
                    top=str(read('winfo','toplevel',path))
                    if str(read('wm','title',top))!=title:continue
                    if button and ((cls=='TButton' and int(read(path,'instate','disabled'))) or (cls=='Button' and str(read(path,'cget','-state'))=='disabled')):continue
                    wx,wy,ww,wh=[int(read('winfo',x,path)) for x in ('rootx','rooty','width','height')]
                    if ww<3 or wh<3:continue
                    point=(wx+ww//2,wy+wh//2)
                    self.matches[title,label,point]=(interp,path)
                    out.append((int(str(read('winfo','id',top)),0),*point))
            except (TclError,ValueError,OSError):continue
        return sorted(set(out))

    def pointer_state(self,title,label,point):
        match=self.matches.get((title,label,point))
        if not match:return None
        interp,button=match
        def read(*query):return self.root.tk.call('send',interp,self.root.tk.call('list',*query))
        try:
            if not self.owner(int(read('pid'))) or not int(read('winfo','viewable',button)):return None
            window=str(read('winfo','toplevel',button))
            if str(read('wm','title',window))!=title or str(read(button,'cget','-text')).strip().rstrip('…')!=label:return None
            current=str(read('focus','-displayof',button))
            raw=read('winfo','pointerxy',button)
            x,y=map(int,self.root.tk.splitlist(raw))
            under=str(read('winfo','containing','-displayof',button,x,y))==button
            focused=bool(current and str(read('winfo','toplevel',current))==window)
            return x,y,under,focused
        except (TclError,ValueError,OSError):return None

    def button_state(self,title,label,point):
        pair=self.matches.get((title,label,point))
        if pair is None:return None
        interp,path=pair;root=self.root
        def read(*query):return root.tk.call('send',interp,root.tk.call('list',*query))
        try:
            if not self.owner(int(read('pid'))) or not int(read('winfo','viewable',path)):return None
            if str(read('wm','title',read('winfo','toplevel',path)))!=title:return None
            if str(read(path,'cget','-text')).strip().rstrip('…')!=label:return None
            cls=str(read('winfo','class',path))
            if cls not in ('Button','TButton'):return None
            enabled=(not int(read(path,'instate','disabled')) if cls=='TButton' else str(read(path,'cget','-state'))!='disabled')
            return (enabled,str(read('focus','-displayof',path))==path,
                    str(read('winfo','containing','-displayof',path,*point))==path,
                    bool(int(read(path,'instate','pressed'))) if cls=='TButton' else None)
        except (TclError,ValueError,OSError):return None
