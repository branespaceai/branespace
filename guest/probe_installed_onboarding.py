"""Inspect the actual setup made by the signed-in operator in the installed application."""
import asyncio
import importlib.util
import json
from pathlib import Path
import sys

from branespace.app.runtime.desktop.selection import load,paths_for
from branespace.app.services.extensions.runtime import load_and_mount_plugin_runtime
from branespace.app.services.onboarding.queries import inspect_onboarding

def main():
    home=Path.home()/".branespace"
    installed=Path(sys.executable).resolve(strict=True).parent.parent
    selection=load(paths_for(home))
    root=installed/"plugins"
    if selection.spec.plugin_source_roots!=(root,) or not (installed/"starter-plugins.json").is_file():
        raise ValueError("The native desktop is not using the installed Starter")
    mounted=load_and_mount_plugin_runtime(home=home,plugin_source_roots=(root,))
    try:
        s=inspect_onboarding(home=home,plugin_source_roots=(root,),mounted_runtime=mounted)
        f=next(item for item in s.foundations if item.plugin_id=="ai.branespace.provider.computer.local_windows")
        defaults=(s.default_inference,s.default_embedding)
        expected=("ai.branespace.provider.ollama.local","ai.branespace.provider.ollama.embedding")
        good=all(row and row.model_id=="granite3.2:latest" and row.provider_id==provider for row,provider in zip(defaults,expected,strict=True))
        record={"configured":s.state=="configured","provider_loaded":f.runtime_loaded and f.activated and f.required,
                "local_defaults":good,"no_blockers":not s.readiness_blockers and not s.restart_required and s.readiness_state=="ready"}
        if not all(record.values()):raise ValueError("The selected installed first-run flow is not ready")
        print(json.dumps({"phase":"direct_onboarding",**record},separators=(",",":")),flush=True)
    finally:asyncio.run(mounted.stop())
    p=Path(__file__).with_name("safe_preapproval.py")
    spec=importlib.util.spec_from_file_location("selected_test",p);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
    q=m.check(home,root)
    result={"phase":"direct_preapproval","prepared":q["prepare"]=="prepared","denied":q["execution"]=="approval_denied",
            "command_effect":q["command_effect"],"approvals":q["human_approvals"]}
    if not result["prepared"] or not result["denied"] or result["command_effect"] or result["approvals"]!=0:raise ValueError("The actual Windows authority check was inconclusive")
    print(json.dumps(result,separators=(",",":")),flush=True)

if __name__=="__main__":
    try:main()
    except Exception as e:
        print(json.dumps({"phase":"failed","category":type(e).__name__}),flush=True);sys.exit(1)
