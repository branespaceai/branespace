import AppKit
import ApplicationServices
import CryptoKit
import Darwin
import Foundation

// All browser interaction is restricted to public controls on the local
// Branespace page that the installed application opened in the default browser.
// Browser URLs and credential-bearing attributes are never emitted or forwarded.
let rehearsalDraft = "First Mac conversation"
typealias NativeAX = AXUIElement

func label(_ element: NativeAX, matches: (String) -> Bool) -> Bool {
    let role = readAttribute(element,kAXRoleAttribute) as? String
    let keys = [kAXTitleAttribute,kAXDescriptionAttribute] +
        ((role == kAXStaticTextRole || role == "AXHeading") ? [kAXValueAttribute] : [])
    return keys.contains { key in
        guard let value=readAttribute(element,key) as? String else { return false }
        return matches(value.trimmingCharacters(in:.whitespacesAndNewlines))
    }
}

func descendants(_ root: NativeAX, stopAtWebAreas: Bool = false) -> [NativeAX] {
    var pending=[root], result=[NativeAX]()
    while let element=pending.popLast() {
        guard result.count < 1900 else {return []}
        result.append(element)
        if stopAtWebAreas && readAttribute(element,kAXRoleAttribute) as? String == "AXWebArea" {continue}
        if let values=readAttribute(element,kAXChildrenAttribute) as? [NativeAX] {
            guard values.count < 480 else {return []}
            pending.append(contentsOf:values)
        }
    }
    return result
}

func waitFor<T>(_ seconds: TimeInterval, _ stage: String, _ read: () -> T?) -> T {
    let until=Date().addingTimeInterval(seconds)
    repeat {
        if let answer=read() {return answer}
        delay()
    } while Date()<until
    finish("first_run_unobserved_"+stage,78)
}

func announced(_ stage: String) {
    FileHandle.standardOutput.write(Data(("first_run_"+stage+"\n").utf8))
}

func offeredPress(_ e: NativeAX) -> Bool {
    guard readAttribute(e,kAXEnabledAttribute) as? Bool != false,
          readAttribute(e,kAXHiddenAttribute) as? Bool != true else {return false}
    var actions:CFArray?
    return AXUIElementCopyActionNames(e,&actions) == .success && (actions as? [String])?.contains(kAXPressAction) == true
}

func exactControl(_ all: [NativeAX], titles: (String)->Bool, roles: Set<String>) -> NativeAX? {
    let matches=all.filter { e in
        guard let role=readAttribute(e,kAXRoleAttribute) as? String, roles.contains(role) else {return false}
        return label(e,matches:titles) && offeredPress(e)
    }
    return matches.count==1 ? matches.first : nil
}

func has(_ nodes:[NativeAX],_ title:String) -> Bool { nodes.contains { label($0,matches:{$0==title}) } }

func markPress(_ stage:String,_ folder:URL) {
    let file=folder.appendingPathComponent(stage+".attempt")
    let fd=Darwin.open(file.path,O_WRONLY|O_NOFOLLOW|O_CREAT|O_EXCL,0o600)
    guard fd>=0 else {finish("first_run_duplicate_or_unrecordable_"+stage,79)}
    let synced=fsync(fd)
    Darwin.close(fd)
    guard synced==0 else {finish("first_run_unrecorded_"+stage,79)}
    announced("attempt_"+stage)
}

func pressOnce(_ element:NativeAX,_ stage:String,_ folder:URL) {
    markPress(stage,folder)
    guard AXUIElementPerformAction(element,kAXPressAction as CFString) == .success else {finish("first_run_uncertain_"+stage,79)}
    announced("pressed_"+stage)
}

func browserNodes(_ browserID:String,storage:Bool,selected: ((String)->Void)? = nil) -> [NativeAX] {
    // Safari W3C automation windows are unrelated. Use the actual default
    // browser's active document after the application's own normal handoff.
    let matches=NSRunningApplication.runningApplications(withBundleIdentifier:browserID).filter { !$0.isTerminated }
    guard matches.count==1,let app=matches.first,app.isActive else {return []}
    let ax=AXUIElementCreateApplication(app.processIdentifier)
    AXUIElementSetMessagingTimeout(ax,2)
    guard let windowValue=readAttribute(ax,kAXFocusedWindowAttribute),CFGetTypeID(windowValue)==AXUIElementGetTypeID() else{return []}
    let window=windowValue as! NativeAX
    let candidates=descendants(window,stopAtWebAreas:true).filter { node in
        guard readAttribute(node,kAXRoleAttribute) as? String=="AXWebArea",
              let value=readAttribute(node,kAXURLAttribute),
              let url=(value as? URL) ?? ((value as? String).flatMap{URL(string:$0)}),
              url.scheme=="http", url.host=="127.0.0.1",let p=url.port,p>1024,p != 5173,p != 8774,
              url.user==nil,url.password==nil,url.fragment==nil else{return false}
        if storage {return url.path=="/storage-setup" && url.query==nil}
        return url.path=="/" && (url.query==nil || url.query!.range(of:
          "^session=[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$",options:.regularExpression) != nil)
    }
    guard candidates.count==1,let area=candidates.first else {return []}
    if !storage, let report=selected, let areaValue=readAttribute(area,kAXURLAttribute),
       let areaURL=(areaValue as? URL) ?? ((areaValue as? String).flatMap{URL(string:$0)}),
       let expectedPort=areaURL.port {
        // A browser can update its selected document URL with replaceState.
        // Match it only against the already validated active local document.
        let documentValue=readAttribute(window,kAXDocumentAttribute)
        let documentURL=(documentValue as? URL) ?? ((documentValue as? String).flatMap{URL(string:$0)})
        for candidate in [areaURL,documentURL].compactMap({$0}) {
            guard candidate.scheme=="http", candidate.host=="127.0.0.1",candidate.port==expectedPort,
                  candidate.user==nil,candidate.password==nil,candidate.path=="/",candidate.fragment==nil,
                  let query=candidate.query,query.range(of:"^session=[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$",options:.regularExpression) != nil else {continue}
            let input="http://127.0.0.1:"+String(expectedPort)+"|"+String(query.dropFirst("session=".count))
            report(SHA256.hash(data:Data(input.utf8)).map{String(format:"%02x",$0)}.joined())
        }
    }
    return descendants(area)
}

func firstRun(_ distribution:String,_ folder:URL) {
    guard AXIsProcessTrusted(), let defaultURL=NSWorkspace.shared.urlForApplication(toOpen:URL(string:"http://127.0.0.1/")!),
          let browserID=Bundle(url:defaultURL)?.bundleIdentifier,
          ["com.apple.Safari","com.google.Chrome","org.mozilla.firefox"].contains(browserID) else {finish("first_run_browser_or_access_unavailable",77)}
    let buttonRoles:Set<String>=[kAXButtonRole,kAXMenuButtonRole,"AXPopUpButton"]
    let source:NativeAX=waitFor(100,"setup_button") {
        let apps=applications()
        guard apps.count==1,let only=apps.first,only.bundleURL?.standardizedFileURL.path==installed.path,
              matchesSubject(only,distribution) else{return nil}
        return visibleButton(only,"Set up Branespace")
    }
    pressOnce(source,"setup",folder)
    let review:NativeAX=waitFor(150,"default_personal_sqlite") {
        let nodes=browserNodes(browserID,storage:true)
        guard nodes.contains(where:{readAttribute($0,kAXRoleAttribute) as? String==kAXRadioButtonRole &&
            (readAttribute($0,kAXValueAttribute) as? NSNumber)?.intValue==1 &&
            label($0,matches:{$0.localizedCaseInsensitiveContains("SQLite")})}) else{return nil}
        return exactControl(nodes,titles:{$0=="Next: Review"},roles:buttonRoles)
    }
    pressOnce(review,"review_local_sqlite",folder)
    let create:NativeAX=waitFor(50,"create_button") {
        exactControl(browserNodes(browserID,storage:true),titles:{$0=="Create database storage"},roles:buttonRoles)
    }
    pressOnce(create,"create_database",folder)
    let open:NativeAX=waitFor(160,"storage_ready") {
        let nodes=browserNodes(browserID,storage:true)
        guard has(nodes,"Personal storage is ready") else{return nil}
        return exactControl(nodes,titles:{$0=="Open Branespace"},roles:buttonRoles)
    }
    pressOnce(open,"open_paired_workspace",folder)
    var selectedHash:String?
    var observed=Set<String>()
    func once(_ category:String) {
        if observed.insert(category).inserted {announced(category)}
    }
    func select(_ value:String) {
        if let prior=selectedHash {
            guard prior==value else {finish("first_run_selected_conversation_changed",78)}
            return
        }
        let target=folder.appendingPathComponent("selected-conversation.sha256")
        do {try Data(value.utf8).write(to:target,options:.withoutOverwriting)}
        catch {finish("first_run_selected_conversation_not_recorded",78)}
        selectedHash=value
        once("selected_conversation_route")
    }
    func workspace()->[NativeAX] {
        let nodes=browserNodes(browserID,storage:false,selected:select)
        if !nodes.isEmpty {once("workspace_document_seen")}
        return nodes
    }
    func goal(_ nodes:[NativeAX])->NativeAX? {
        let fields=nodes.filter { element in
            guard let role=readAttribute(element,kAXRoleAttribute) as? String,
                  [kAXTextAreaRole,kAXTextFieldRole].contains(role),
                  readAttribute(element,kAXHiddenAttribute) as? Bool != true else {return false}
            if label(element,matches:{$0=="Goal"}) {return true}
            if readAttribute(element,kAXPlaceholderValueAttribute) as? String=="Ask the agent, paste files or images, or enter a command…" {return true}
            if let linked=readAttribute(element,kAXTitleUIElementAttribute),
               CFGetTypeID(linked)==AXUIElementGetTypeID() {
                return label(linked as! NativeAX,matches:{$0=="Goal"})
            }
            return false
        }
        return fields.count==1 ? fields.first:nil
    }
    func witness(_ nodes:[NativeAX]) {
        if let field=goal(nodes) {
            once("composer_seen")
            if readAttribute(field,kAXEnabledAttribute) as? Bool==false {once("composer_disabled_observed")}
        }
        if has(nodes,"Send message") {once("send_control_seen")}
        if has(nodes,"Choose a run profile") {once("profile_choice_offered")}
        if has(nodes,"Agentic conversation") {once("conversation_reader_seen")}
        if has(nodes,"Compose a message") {once("conversation_composer_group_seen")}
    }
    enum Arrival {case setup(NativeAX), conversation}
    let arrival:Arrival=waitFor(180,"normal_paired_workspace") {
        let nodes=workspace()
        witness(nodes)
        let dialogs=nodes.filter { e in
            let role=readAttribute(e,kAXSubroleAttribute) as? String ?? ""
            return (role.localizedCaseInsensitiveContains("dialog") || readAttribute(e,kAXRoleAttribute) as? String==kAXGroupRole)
                && label(e,matches:{$0=="branespace.ai setup - onboarding Wizard" || $0=="Branespace setup"})
        }
        if dialogs.count==1,let wizard=dialogs.first,
           let close=exactControl(descendants(wizard),titles:{$0=="Close"},roles:buttonRoles) {return .setup(close)}
        return dialogs.isEmpty && selectedHash != nil && goal(nodes) != nil ? .conversation:nil
    }
    if case .setup(let close)=arrival {
        pressOnce(close,"close_optional_provider_wizard",folder)
        let confirm:NativeAX=waitFor(30,"finish_later_confirmation") {
            let nodes=workspace()
            guard has(nodes,"Close setup?") else {return nil}
            return exactControl(nodes,titles:{$0=="Close setup"},roles:buttonRoles)
        }
        pressOnce(confirm,"confirm_finish_later",folder)
    }
    let input:NativeAX=waitFor(85,"editable_paired_composer") {
        let nodes=workspace()
        witness(nodes)
        guard selectedHash != nil, let field=goal(nodes), readAttribute(field,kAXEnabledAttribute) as? Bool==true,
              readAttribute(field,kAXValueAttribute) as? String=="" else {return nil}
        return field
    }
    announced("paired_conversation_editable")
    _=AXUIElementSetAttributeValue(input,kAXFocusedAttribute as CFString,kCFBooleanTrue)
    let _:NativeAX=waitFor(12,"focused_conversation_composer"){
        let nodes=workspace()
        guard let field=goal(nodes),readAttribute(field,kAXFocusedAttribute) as? Bool==true,
              readAttribute(field,kAXEnabledAttribute) as? Bool==true,
              readAttribute(field,kAXValueAttribute) as? String=="" else{return nil}
        return field
    }
    let targets=NSRunningApplication.runningApplications(withBundleIdentifier:browserID).filter{$0.isActive}
    guard targets.count==1,let pid=targets.first?.processIdentifier else {finish("first_run_selected_browser_changed",78)}
    let src=CGEventSource(stateID:.combinedSessionState)
    guard let text=CGEvent(keyboardEventSource:src,virtualKey:0,keyDown:true),
          let textUp=CGEvent(keyboardEventSource:src,virtualKey:0,keyDown:false) else {finish("first_run_text_input_unavailable",78)}
    let chars=Array(rehearsalDraft.utf16)
    chars.withUnsafeBufferPointer { p in
        text.keyboardSetUnicodeString(stringLength:chars.count,unicodeString:p.baseAddress)
        textUp.keyboardSetUnicodeString(stringLength:chars.count,unicodeString:p.baseAddress)
    }
    markPress("type_local_draft",folder)
    text.postToPid(pid);textUp.postToPid(pid)
    let _:NativeAX=waitFor(30,"typed_conversation_draft"){
        let nodes=workspace()
        guard let field=goal(nodes),readAttribute(field,kAXEnabledAttribute) as? Bool==true,
              readAttribute(field,kAXValueAttribute) as? String==rehearsalDraft else{return nil}
        return field
    }
    announced("typed_local_draft_verified")
    announced("paired_conversation_visible")
    finish("public_setup_and_paired_conversation_verified",0)
}

func shutdownFirstRun(_ distribution:String, _ folder:URL) {
    let matches=applications().filter{$0.bundleURL?.standardizedFileURL.path==installed.path && matchesSubject($0,distribution)}
    guard matches.count==1,let app=matches.first else {finish("shutdown_app_unavailable",78)}
    _ = app.activate()
    let action:NativeAX=waitFor(25,"shutdown_control") {visibleButton(app,"Stop Branespace…")}
    // The first button runs an AppKit modal loop. Observe the actual dialog
    // on this thread while the single AXPress may still be awaiting its reply.
    final class StopTarget: @unchecked Sendable {
        let element: NativeAX
        init(_ value:NativeAX) {element=value}
    }
    let target=StopTarget(action), group=DispatchGroup()
    markPress("stop_owned_workspace",folder)
    DispatchQueue.global().async(group:group) {
        _=AXUIElementPerformAction(target.element,kAXPressAction as CFString)
    }
    let confirm:NativeAX=waitFor(25,"shutdown_confirmation"){
        guard app.isActive,let windows=readAttribute(AXUIElementCreateApplication(app.processIdentifier),kAXWindowsAttribute) as? [NativeAX] else {return nil}
        for win in windows {
            let nodes=descendants(win)
            if has(nodes,"Stop Branespace?"),let button=exactControl(nodes,titles:{$0=="Stop Branespace"},roles:[kAXButtonRole]) {
                return button
            }
        }
        return nil
    }
    announced("stop_request_observed_at_modal")
    pressOnce(confirm,"confirm_stop_owned_workspace",folder)
    let _:NativeAX=waitFor(45,"stopped_native_workspace"){visibleButton(app,"Open Branespace")}
    guard group.wait(timeout:.now()+5) == .success else {finish("first_run_stop_request_unsettled",79)}
    finish("owned_workspace_stop_confirmed",0)
}
