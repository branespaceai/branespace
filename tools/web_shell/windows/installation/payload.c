/* Exact Authenticode/catalog verification retained through inert payload use. */
#ifndef UNICODE
#define UNICODE
#endif
#ifndef _UNICODE
#define _UNICODE
#endif
#define _WIN32_WINNT 0x0A00
#include "payload.h"
#include "application_files.h"
#include <wintrust.h>
#include <softpub.h>
#include <mssip.h>
#include <mscat.h>
#include <bcrypt.h>
#include <strsafe.h>
#include <string.h>

#ifndef WTD_DISABLE_MD2_MD4
#define WTD_DISABLE_MD2_MD4 0x2000UL
#endif

#ifndef BRANESPACE_WINDOWS_INSTALLER
#error Payload verification belongs only to the native installation owner.
#endif

enum { MANIFEST, CATALOG, ARCHIVE, INSTALLER, INPUTS };
static const wchar_t *const names[INPUTS] = {
    L"payload.json", L"payload.cat", L"application.zip", L"BranespaceInstaller.exe"
};
struct bw_verified_payload {
    DWORD thread;
    struct bw_principals principals;
    struct bw_namespace space;
    HANDLE files[INPUTS];
    BY_HANDLE_FILE_INFORMATION facts[INPUTS];
    char version[24], architecture[16], compatibility[65], archive[65], pins[8][65];
    const char *signers[8];
    struct bw_payload_selection selection;
};

#ifdef BRANESPACE_PAYLOAD_TRACE
#include <stdio.h>
#define REQUIRE(test) do { if (!(test)) { fprintf(stderr, "payload-line=%d error=%lu\n", __LINE__, (unsigned long)GetLastError()); goto done; } } while (0)
#else
#define REQUIRE(test) do { if (!(test)) goto done; } while (0)
#endif

static int authorized(BwVerifiedPayload *p) {
    HANDLE token = NULL;
    BOOL member = FALSE;
    if (!p || p->thread != GetCurrentThreadId()) return 0;
    if (OpenThreadToken(GetCurrentThread(), TOKEN_QUERY, TRUE, &token)) {
        CloseHandle(token); return 0;
    }
    return GetLastError() == ERROR_NO_TOKEN &&
        CheckTokenMembership(NULL, p->principals.administrators, &member) &&
        (member || EqualSid(p->principals.user, p->principals.system));
}

static int hex(const char *text) {
    if (!text || strnlen(text, 65) != 64) return 0;
    for (size_t i = 0; i < 64; ++i)
        if (!((text[i] >= '0' && text[i] <= '9') || (text[i] >= 'a' && text[i] <= 'f'))) return 0;
    return 1;
}

static int version(const char *text) {
    if (!text || strnlen(text, 24) >= 24) return 0;
    const char *cursor = text;
    for (unsigned field = 0; field < 3; ++field) {
        const char *start = cursor;
        while (*cursor >= '0' && *cursor <= '9') ++cursor;
        if (cursor == start || cursor - start > 4 || (cursor - start > 1 && *start == '0')) return 0;
        if (field < 2 && *cursor++ != '.') return 0;
    }
    if (!*cursor) return 1;
    if (*cursor == 'a' || *cursor == 'b') ++cursor;
    else if (cursor[0] == 'r' && cursor[1] == 'c') cursor += 2;
    else return 0;
    const char *start = cursor;
    if (*start < '1' || *start > '9') return 0;
    while (*cursor >= '0' && *cursor <= '9') ++cursor;
    return !*cursor && cursor - start <= 4;
}

static int selection_ok(const struct bw_payload_selection *s) {
    if (!s || !version(s->version) || !s->architecture || strcmp(s->architecture, "x86_64") ||
        !hex(s->compatibility_sha256) || !hex(s->archive_sha256) ||
        !s->archive_bytes || s->archive_bytes > 0x7fffffffffffffffULL ||
        !s->signer_sha256 || !s->signer_count || s->signer_count > 8) return 0;
    for (size_t i = 0; i < s->signer_count; ++i) {
        if (!hex(s->signer_sha256[i])) return 0;
        for (size_t j = 0; j < i; ++j)
            if (!strcmp(s->signer_sha256[i], s->signer_sha256[j])) return 0;
    }
    return 1;
}

static void encoded(const BYTE digest[32], char text[65]) {
    const char alphabet[] = "0123456789abcdef";
    for (size_t i = 0; i < 32; ++i) {
        text[2 * i] = alphabet[digest[i] >> 4];
        text[2 * i + 1] = alphabet[digest[i] & 15];
    }
    text[64] = '\0';
}

static int digest(HANDLE file, BYTE value[32]) {
    BCRYPT_ALG_HANDLE algorithm = NULL;
    BCRYPT_HASH_HANDLE hash = NULL;
    BYTE buffer[65536];
    DWORD count = 0;
    LARGE_INTEGER zero = {0};
    int ok = 0;
    REQUIRE(SetFilePointerEx(file, zero, NULL, FILE_BEGIN) &&
        BCryptOpenAlgorithmProvider(&algorithm, BCRYPT_SHA256_ALGORITHM, NULL, 0) >= 0 &&
        BCryptCreateHash(algorithm, &hash, NULL, 0, NULL, 0, 0) >= 0);
    for (;;) {
        REQUIRE(ReadFile(file, buffer, sizeof(buffer), &count, NULL));
        if (!count) break;
        REQUIRE(BCryptHashData(hash, buffer, count, 0) >= 0);
    }
    REQUIRE(BCryptFinishHash(hash, value, 32, 0) >= 0 &&
        SetFilePointerEx(file, zero, NULL, FILE_BEGIN));
    ok = 1;
done:
    if (hash) BCryptDestroyHash(hash);
    if (algorithm) BCryptCloseAlgorithmProvider(algorithm, 0);
    return ok;
}

static int signed_by(HANDLE file, const wchar_t *path, const struct bw_payload_selection *s) {
    GUID action = WINTRUST_ACTION_GENERIC_VERIFY_V2;
    WINTRUST_FILE_INFO input = {0};
    WINTRUST_DATA trust = {0};
    BYTE digest_value[32]; char pin[65]; DWORD size = sizeof(digest_value);
    int ok = 0;
    input.cbStruct = sizeof(input); input.pcwszFilePath = path; input.hFile = file;
    trust.cbStruct = sizeof(trust); trust.dwUIChoice = WTD_UI_NONE;
    trust.dwUnionChoice = WTD_CHOICE_FILE; trust.pFile = &input;
    trust.dwStateAction = WTD_STATEACTION_VERIFY;
    trust.dwProvFlags = WTD_REVOCATION_CHECK_CHAIN_EXCLUDE_ROOT | WTD_DISABLE_MD2_MD4;
    LONG status = WinVerifyTrust(INVALID_HANDLE_VALUE, &action, &trust);
#ifdef BRANESPACE_PAYLOAD_TRACE
    if (status != ERROR_SUCCESS) fprintf(stderr, "signature-status=%lx\n", (unsigned long)status);
#endif
    REQUIRE(status == ERROR_SUCCESS);
    CRYPT_PROVIDER_DATA *provider = WTHelperProvDataFromStateData(trust.hWVTStateData);
    CRYPT_PROVIDER_SGNR *signer = provider ? WTHelperGetProvSignerFromChain(provider, 0, FALSE, 0) : NULL;
    REQUIRE(signer && !signer->dwError && signer->csCertChain && signer->pasCertChain &&
        signer->pasCertChain[0].pCert &&
        CryptHashCertificate2(BCRYPT_SHA256_ALGORITHM, 0, NULL,
            signer->pasCertChain[0].pCert->pbCertEncoded,
            signer->pasCertChain[0].pCert->cbCertEncoded, digest_value, &size) && size == 32);
    encoded(digest_value, pin);
    for (size_t i = 0; i < s->signer_count; ++i) if (!strcmp(pin, s->signer_sha256[i])) ok = 1;
done:
    trust.dwStateAction = WTD_STATEACTION_CLOSE;
    WinVerifyTrust(INVALID_HANDLE_VALUE, &action, &trust);
    return ok;
}

static int catalog_member(wchar_t *path, const BYTE manifest[32]) {
    HANDLE catalog = CryptCATOpen(path, 0, 0, 1, 0);
    CRYPTCATMEMBER *member = NULL;
    CRYPTCATATTRIBUTE *attribute = NULL;
    unsigned count = 0, sha256 = 0;
    int ok = 0;
    REQUIRE(catalog && catalog != INVALID_HANDLE_VALUE);
    /* The first two public CRYPTCATSTORE fields are stable. Some import
     * libraries omit this documented export; resolve it from the already
     * loaded native Wintrust module, never an alternate DLL or parser. */
    struct catalog_header { DWORD cbStruct, dwPublicVersion; };
    typedef struct catalog_header *(WINAPI *CatalogStore)(HANDLE);
    CatalogStore describe = NULL;
    FARPROC symbol = GetProcAddress(GetModuleHandleW(L"wintrust.dll"), "CryptCATStoreFromHandle");
    _Static_assert(sizeof(symbol) == sizeof(describe), "Windows function-pointer size");
    memcpy(&describe, &symbol, sizeof(describe));
    REQUIRE(describe);
    const struct catalog_header *store = describe(catalog);
    REQUIRE(store && store->cbStruct >= sizeof(*store) && store->dwPublicVersion == 0x200);
    /* A catalog-level FilePath describes an extra empty file. No such member
     * is admitted. Other native metadata cannot grant payload authority. */
    while ((attribute = CryptCATEnumerateCatAttr(catalog, attribute))) {
        REQUIRE(++count <= 16 && attribute->pwszReferenceTag &&
            _wcsicmp(attribute->pwszReferenceTag, L"FilePath"));
    }
    count = 0;
    while ((member = CryptCATEnumerateMember(catalog, member))) {
        REQUIRE(++count <= 16 && member->pIndirectData && member->pIndirectData->DigestAlgorithm.pszObjId);
        const char *algorithm = member->pIndirectData->DigestAlgorithm.pszObjId;
        /* Version 2 may include SHA-1 attribute hashes. They grant no file
         * admission; exactly one SHA-256 payload manifest must still match. */
        if (!strcmp(algorithm, szOID_OIWSEC_sha1)) continue;
        REQUIRE(!strcmp(algorithm, szOID_NIST_sha256) && ++sha256 == 1 &&
            member->pIndirectData->Digest.cbData == 32 && member->pIndirectData->Digest.pbData &&
            !memcmp(member->pIndirectData->Digest.pbData, manifest, 32));
        attribute = NULL;
        unsigned attributes = 0, found = 0;
        while ((attribute = CryptCATEnumerateAttr(catalog, member, attribute))) {
            REQUIRE(++attributes <= 16 && attribute->pwszReferenceTag);
            if (_wcsicmp(attribute->pwszReferenceTag, L"FilePath")) continue;
            const wchar_t expected[] = L"payload.json";
            REQUIRE(++found == 1 && attribute->pbValue &&
                (attribute->cbValue == sizeof(expected) || attribute->cbValue == sizeof(expected) - sizeof(wchar_t)) &&
                !memcmp(attribute->pbValue, expected, attribute->cbValue));
        }
        REQUIRE(found == 1);
    }
    ok = sha256 == 1;
done:
    if (catalog && catalog != INVALID_HANDLE_VALUE) CryptCATClose(catalog);
    return ok;
}

static int manifest(HANDLE file, const struct bw_payload_selection *s,
                    char installer_digest[65], ULONGLONG *installer_size) {
    char raw[4097], prefix[512];
    LARGE_INTEGER size, zero = {0};
    DWORD read = 0;
    if (!GetFileSizeEx(file, &size) || size.QuadPart < 1 || size.QuadPart > 4096 ||
        !SetFilePointerEx(file, zero, NULL, FILE_BEGIN) ||
        !ReadFile(file, raw, (DWORD)size.QuadPart, &read, NULL) || read != (DWORD)size.QuadPart ||
        memchr(raw, '\0', read)) return 0;
    raw[read] = '\0';
    if (FAILED(StringCchPrintfA(prefix, sizeof(prefix),
        "{\"schema\":\"branespace.windows_download.v1\",\"version\":\"%s\",\"architecture\":\"%s\","
        "\"compatibility_sha256\":\"%s\",\"archive_sha256\":\"%s\",\"archive_bytes\":%llu,\"installer_sha256\":\"",
        s->version, s->architecture, s->compatibility_sha256, s->archive_sha256, s->archive_bytes))) return 0;
    size_t length = strlen(prefix);
    if (read < length + 64 || memcmp(raw, prefix, length)) return 0;
    memcpy(installer_digest, raw + length, 64); installer_digest[64] = '\0';
    if (!hex(installer_digest)) return 0;
    const char *cursor = raw + length + 64;
    const char field[] = "\",\"installer_bytes\":";
    if (strncmp(cursor, field, sizeof(field) - 1)) return 0;
    cursor += sizeof(field) - 1;
    if (*cursor < '1' || *cursor > '9') return 0;
    ULONGLONG value = 0;
    while (*cursor >= '0' && *cursor <= '9') {
        value = value * 10 + (unsigned)(*cursor++ - '0');
        if (value > 67108864) return 0;
    }
    if (strcmp(cursor, "}\n")) return 0;
    *installer_size = value;
    return 1;
}

static int same(const BY_HANDLE_FILE_INFORMATION *a, const BY_HANDLE_FILE_INFORMATION *b) {
    return a->dwVolumeSerialNumber == b->dwVolumeSerialNumber &&
        a->nFileIndexHigh == b->nFileIndexHigh && a->nFileIndexLow == b->nFileIndexLow &&
        a->nFileSizeHigh == b->nFileSizeHigh && a->nFileSizeLow == b->nFileSizeLow &&
        !CompareFileTime(&a->ftLastWriteTime, &b->ftLastWriteTime);
}

int bw_payload_current(BwVerifiedPayload *p) {
    wchar_t path[PATH_CAPACITY];
    if (!authorized(p) || !bw_facts(p->space.app, 1) ||
        bw_access_profile(p->space.app, &p->principals, 2, 1) != 2 ||
        !bw_canonical(p->space.app, path) || wcscmp(path, p->space.application)) return 0;
    for (size_t i = 0; i < p->space.count; ++i)
        if (!bw_facts(p->space.ancestors[i], 1) ||
            bw_access_profile(p->space.ancestors[i], &p->principals, 3, 1) != 3) return 0;
    for (unsigned i = 0; i < INPUTS; ++i) {
        BY_HANDLE_FILE_INFORMATION observed;
        if (!bw_facts(p->files[i], 0) || bw_access_profile(p->files[i], &p->principals, 2, 0) != 2 ||
            !GetFileInformationByHandle(p->files[i], &observed) || !same(&observed, &p->facts[i]) ||
            FAILED(StringCchPrintfW(path, PATH_CAPACITY, L"%s\\%s", p->space.application, names[i]))) return 0;
        HANDLE named = bw_open_path(path, 0);
        int matched = named != INVALID_HANDLE_VALUE && GetFileInformationByHandle(named, &observed) && same(&observed, &p->facts[i]);
        if (named != INVALID_HANDLE_VALUE) CloseHandle(named);
        if (!matched) return 0;
    }
    return 1;
}

BwVerifiedPayload *bw_payload_verify(const wchar_t *directory, const struct bw_payload_selection *s) {
    if (!selection_ok(s)) return NULL;
    BwVerifiedPayload *p = HeapAlloc(GetProcessHeap(), HEAP_ZERO_MEMORY, sizeof(*p));
    if (!p) return NULL;
    /* Preserve the exact selection/policy across native trust calls and later
     * candidate admission, independent of caller buffer lifetime or edits. */
    memcpy(p->version, s->version, strlen(s->version)+1);
    memcpy(p->architecture, s->architecture, strlen(s->architecture)+1);
    memcpy(p->compatibility, s->compatibility_sha256, 65);
    memcpy(p->archive, s->archive_sha256, 65);
    for (size_t i = 0; i < s->signer_count; ++i) {
        memcpy(p->pins[i], s->signer_sha256[i], 65); p->signers[i] = p->pins[i];
    }
    p->selection = (struct bw_payload_selection){p->version, p->architecture,
        p->compatibility, p->archive, s->archive_bytes, p->signers, s->signer_count};
    s = &p->selection;
    p->thread = GetCurrentThreadId(); p->space.app = INVALID_HANDLE_VALUE;
    for (unsigned i = 0; i < INPUTS; ++i) p->files[i] = INVALID_HANDLE_VALUE;
    wchar_t path[PATH_CAPACITY];
    BYTE hash[32]; char text[65], installer_digest[65]; ULONGLONG installer_size = 0;
    int ok = 0;
    REQUIRE(bw_principals(&p->principals) && authorized(p) &&
        bw_namespace_open(directory, &p->principals, &p->space, 0));
    for (unsigned i = 0; i < INPUTS; ++i) {
        LARGE_INTEGER size;
        ULONGLONG limit = i == MANIFEST ? 4096 : i == CATALOG ? 16777216 : i == ARCHIVE ? s->archive_bytes : 67108864;
        REQUIRE(SUCCEEDED(StringCchPrintfW(path, PATH_CAPACITY, L"%s\\%s", p->space.application, names[i])) &&
            (p->files[i] = bw_open_path(path, 0)) != INVALID_HANDLE_VALUE &&
            bw_access_profile(p->files[i], &p->principals, 2, 0) == 2 && GetFileSizeEx(p->files[i], &size) &&
            size.QuadPart > 0 && (ULONGLONG)size.QuadPart <= limit &&
            (i != ARCHIVE || (ULONGLONG)size.QuadPart == s->archive_bytes) &&
            GetFileInformationByHandle(p->files[i], &p->facts[i]));
    }
    REQUIRE(SUCCEEDED(StringCchPrintfW(path, PATH_CAPACITY, L"%s\\payload.cat", p->space.application)) &&
        signed_by(p->files[CATALOG], path, s) && digest(p->files[MANIFEST], hash) &&
        catalog_member(path, hash) && manifest(p->files[MANIFEST], s, installer_digest, &installer_size));
    REQUIRE(digest(p->files[ARCHIVE], hash)); encoded(hash, text);
    REQUIRE(!strcmp(text, s->archive_sha256) && digest(p->files[INSTALLER], hash)); encoded(hash, text);
    REQUIRE(!strcmp(text, installer_digest) &&
        (((ULONGLONG)p->facts[INSTALLER].nFileSizeHigh << 32) | p->facts[INSTALLER].nFileSizeLow) == installer_size &&
        SUCCEEDED(StringCchPrintfW(path, PATH_CAPACITY, L"%s\\BranespaceInstaller.exe", p->space.application)) &&
        signed_by(p->files[INSTALLER], path, s) && bw_payload_current(p));
    ok = 1;
done:
    if (ok) return p;
    bw_payload_release(p);
    return NULL;
}

HANDLE bw_payload_archive(BwVerifiedPayload *p) {
    LARGE_INTEGER zero = {0};
    return bw_payload_current(p) && SetFilePointerEx(p->files[ARCHIVE], zero, NULL, FILE_BEGIN)
        ? p->files[ARCHIVE] : INVALID_HANDLE_VALUE;
}

/* These checks do not prove archive membership by themselves. The candidate
 * owner calls them only on output from its own successful materialization. */
int bw_payload_entry(BwVerifiedPayload *p, HANDLE file, const wchar_t *path) {
    LARGE_INTEGER zero = {0};
    return bw_payload_current(p) && path && bw_facts(file, 0) &&
        bw_access_profile(file, &p->principals, 2, 0) == 2 &&
        SetFilePointerEx(file, zero, NULL, FILE_BEGIN) &&
        signed_by(file, path, &p->selection) && bw_payload_current(p);
}

int bw_payload_compatibility(BwVerifiedPayload *p, HANDLE file) {
    BYTE raw[32]; char text[65];
    if (!bw_payload_current(p) || !bw_facts(file, 0) ||
        bw_access_profile(file, &p->principals, 2, 0) != 2 || !digest(file, raw)) return 0;
    encoded(raw, text);
    return !strcmp(text, p->compatibility) && bw_payload_current(p);
}

void bw_payload_release(BwVerifiedPayload *p) {
    if (!p) return;
    for (unsigned i = 0; i < INPUTS; ++i)
        if (p->files[i] != INVALID_HANDLE_VALUE) CloseHandle(p->files[i]);
    bw_namespace_close(&p->space); bw_free_principals(&p->principals);
    HeapFree(GetProcessHeap(), 0, p);
}

int bw_payload_selection_digests(BwVerifiedPayload *p, char archive[65], char compatibility[65]) {
    if (!archive || !compatibility || !bw_payload_current(p)) return 0;
    memcpy(archive, p->archive, 65); memcpy(compatibility, p->compatibility, 65);
    return 1;
}
