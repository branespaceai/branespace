#ifndef BRANESPACE_WINDOWS_OWNER_LAUNCH_H
#define BRANESPACE_WINDOWS_OWNER_LAUNCH_H
#include <windows.h>

/* Installer-only, fixed ordinary-owner handoffs. The caller first authenticates
 * the installed application, freezes its public inventory and opens the owner
 * channel. No command, private path, password or environment is accepted here.
 * All calls and release stay on the creating thread (local COM apartment). */
typedef struct bw_owner_launch BwOwnerLaunch;
BwOwnerLaunch *bw_owner_launch_prepare(const wchar_t *application,
    const wchar_t *owner_sid, const wchar_t *request_id);
/* Same bounded read-only task, executing the authenticated candidate
 * entry with its closed preflight operation. The coordinator supplies the
 * candidate path only from a retained BwVerifiedCandidate. */
BwOwnerLaunch *bw_owner_launch_preflight(const wchar_t *application,
    const wchar_t *owner_sid, const wchar_t *request_id);
/* Separate task profile for a retained authenticated candidate's fixed update
 * entry. No Scheduler deadline, hard termination, triggers or restarts. This
 * adapter grants no instance/update authority; the coordinator must retain the
 * candidate, verify the owner channel and bind every closed phase itself.
 * The entry/protocol integration is separate from this scheduler adapter. */
BwOwnerLaunch *bw_owner_launch_update(const wchar_t *application,
    const wchar_t *owner_sid, const wchar_t *request_id);
/* Explicit recovery uses a fresh transport UUID, separate from the original
 * logical update ID in its authenticated request. Unknown old tasks are retained.
 * Recovery permits completed settlement only; it cannot cancel the old update. */
BwOwnerLaunch *bw_owner_launch_recovery(const wchar_t *application,
    const wchar_t *owner_sid, const wchar_t *request_id);
/* Same non-terminating task profile, closed removal entry and distinct task
 * namespace. It cannot be cleaned up through the read-only Stop path. */
BwOwnerLaunch *bw_owner_launch_removal(const wchar_t *application,
    const wchar_t *owner_sid, const wchar_t *request_id);
/* Exactly one create/run attempt. Success means only that Windows accepted the
 * request. Only the independently verified owner-channel response proves that
 * inspection occurred. Missing interactive login is never update readiness. */
int bw_owner_launch_start(BwOwnerLaunch *launch, ULONGLONG until);
/* Stops/removes only this exact freshly created read-only task. Never targets
 * an instance startup task or Core. Changed/uncertain tasks remain untouched.
 * No trigger or restart is installed; the read-only action has a 2-minute limit.
 * timeout_ms bounds the settlement loop, not Windows COM calls themselves. */
int bw_owner_launch_finish(BwOwnerLaunch *launch, DWORD timeout_ms);
/* The trusted coordinator may call this ONLY after the exact authenticated
 * channel confirms cancellation or completion and private custody has settled.
 * A stopped process or missing reply is not such confirmation. This only waits
 * for the exact task to exit and removes it; it never calls Stop. Unknown,
 * running, queued or altered tasks remain registered. A failed cleanup does not
 * undo the observed owner result, and never authorizes replaying the update.
 * The read-only finish entry refuses update tasks even before they start. */
enum bw_owner_update_terminal {
    BW_OWNER_UPDATE_CANCELLED = 1,
    BW_OWNER_UPDATE_COMPLETED = 2
};
int bw_owner_launch_complete_update(BwOwnerLaunch *launch,
    enum bw_owner_update_terminal terminal, DWORD timeout_ms);
int bw_owner_launch_complete_removal(BwOwnerLaunch *launch,
    enum bw_owner_update_terminal terminal, DWORD timeout_ms);
void bw_owner_launch_release(BwOwnerLaunch *launch);
#endif
