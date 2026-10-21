#ifndef BRANESPACE_WINDOWS_OWNER_LAUNCH_H
#define BRANESPACE_WINDOWS_OWNER_LAUNCH_H
#include <windows.h>

/* Installer-only, fixed read-only inspection. The caller first authenticates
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
/* Exactly one create/run attempt. Success means only that Windows accepted the
 * request. Only the independently verified owner-channel response proves that
 * inspection occurred. Missing interactive login is never update readiness. */
int bw_owner_launch_start(BwOwnerLaunch *launch);
/* Stops/removes only this exact freshly created read-only task. Never targets
 * an instance startup task or Core. Changed/uncertain tasks remain untouched.
 * No trigger or restart is installed; the read-only action has a 2-minute limit.
 * timeout_ms bounds the settlement loop, not Windows COM calls themselves. */
int bw_owner_launch_finish(BwOwnerLaunch *launch, DWORD timeout_ms);
void bw_owner_launch_release(BwOwnerLaunch *launch);
#endif
