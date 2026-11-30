#ifndef BRANESPACE_WINDOWS_VERIFIED_PAYLOAD_H
#define BRANESPACE_WINDOWS_VERIFIED_PAYLOAD_H
#include <windows.h>
#include <stddef.h>

/* Installer-owned verification of inert inputs in a protected staging tree.
 * The trusted bootstrap supplies all selection and signer pins. The directory
 * must already be Administrators/SYSTEM owned with the shared read-only profile;
 * copying untrusted downloads there confers no execution authority.
 * Native chain verification may perform OS certificate-network retrieval.
 * Its synchronous calls have no application-enforced hard deadline. */
struct bw_payload_selection {
    const char *version, *architecture, *compatibility_sha256, *archive_sha256;
    ULONGLONG archive_bytes;
    const char *const *signer_sha256;
    size_t signer_count;
};
typedef struct bw_verified_payload BwVerifiedPayload;
BwVerifiedPayload *bw_payload_verify(const wchar_t *directory,
                                    const struct bw_payload_selection *selection);
/* Borrowed read handle, positioned at zero on return. Use only on the creating
 * thread while custody is retained. Never close it or authorize reopened paths.
 * Extraction, executable admission, candidate leases and replacement are separate.
 * No candidate code or private instance is opened by this API. */
HANDLE bw_payload_archive(BwVerifiedPayload *payload);
int bw_payload_current(BwVerifiedPayload *payload);
/* Internal candidate-owner checks against the captured selection. These alone
 * prove neither archive membership nor permission to execute a caller's path. */
int bw_payload_entry(BwVerifiedPayload *payload, HANDLE file, const wchar_t *path);
int bw_payload_compatibility(BwVerifiedPayload *payload, HANDLE file);
/* Copy only the already authenticated, retained selection coordinates. */
int bw_payload_selection_digests(BwVerifiedPayload *payload, char archive[65], char compatibility[65]);
void bw_payload_release(BwVerifiedPayload *payload);
#endif
