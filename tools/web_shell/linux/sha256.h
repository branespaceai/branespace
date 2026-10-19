#ifndef BRANESPACE_LINUX_SHA256_H
#define BRANESPACE_LINUX_SHA256_H
/* Streaming SHA-256 for application-byte comparison before Python is loaded.
 * FIPS 180-4 sections 4.1.2, 4.2.2, 5 and 6.2:
 * https://nvlpubs.nist.gov/nistpubs/FIPS/NIST.FIPS.180-4.pdf
 * No signing keys, authentication or FIPS certification are implied. Keeping
 * this private primitive in the native image avoids a crypto library inside
 * the application tree that this helper must permit the installer to replace. */
#include <stdint.h>
#include <stddef.h>
#include <string.h>

typedef struct {
    uint32_t words[8];
    uint64_t bytes;
    unsigned char block[64];
    size_t used;
} brane_sha256;

static uint32_t brane_rotr(uint32_t value, unsigned count) {
    return (value >> count) | (value << (32 - count));
}

static void brane_sha256_block(brane_sha256 *hash, const unsigned char *block) {
    static const uint32_t constants[64] = {
        0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
        0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
        0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
        0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
        0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
        0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
        0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
        0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2
    };
    uint32_t schedule[64];
    for (unsigned i = 0; i < 16; i++)
        schedule[i] = ((uint32_t)block[4*i] << 24) | ((uint32_t)block[4*i+1] << 16) |
                      ((uint32_t)block[4*i+2] << 8) | block[4*i+3];
    for (unsigned i = 16; i < 64; i++) {
        uint32_t x = schedule[i-15], y = schedule[i-2];
        schedule[i] = (brane_rotr(x, 7) ^ brane_rotr(x, 18) ^ (x >> 3)) + schedule[i-16] +
                      (brane_rotr(y, 17) ^ brane_rotr(y, 19) ^ (y >> 10)) + schedule[i-7];
    }
    uint32_t a = hash->words[0], b = hash->words[1], c = hash->words[2], d = hash->words[3];
    uint32_t e = hash->words[4], f = hash->words[5], g = hash->words[6], h = hash->words[7];
    for (unsigned i = 0; i < 64; i++) {
        uint32_t first = h + (brane_rotr(e, 6) ^ brane_rotr(e, 11) ^ brane_rotr(e, 25)) +
                         ((e & f) ^ (~e & g)) + constants[i] + schedule[i];
        uint32_t second = (brane_rotr(a, 2) ^ brane_rotr(a, 13) ^ brane_rotr(a, 22)) +
                          ((a & b) ^ (a & c) ^ (b & c));
        h = g; g = f; f = e; e = d + first;
        d = c; c = b; b = a; a = first + second;
    }
    hash->words[0] += a; hash->words[1] += b; hash->words[2] += c; hash->words[3] += d;
    hash->words[4] += e; hash->words[5] += f; hash->words[6] += g; hash->words[7] += h;
}

static void brane_sha256_init(brane_sha256 *hash) {
    *hash = (brane_sha256){ .words = {
        0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a,
        0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19
    }, .bytes = 0, .block = {0}, .used = 0};
}

static void brane_sha256_update(brane_sha256 *hash, const void *bytes, size_t count) {
    const unsigned char *cursor = (const unsigned char *)bytes;
    hash->bytes += count; /* Callers bound file/tree inputs well below 2^61 bytes. */
    while (count) {
        size_t take = count < 64 - hash->used ? count : 64 - hash->used;
        memcpy(hash->block + hash->used, cursor, take);
        hash->used += take; cursor += take; count -= take;
        if (hash->used == 64) {
            brane_sha256_block(hash, hash->block);
            hash->used = 0;
        }
    }
}

static void brane_sha256_hex(brane_sha256 *hash, char output[65]) {
    static const char hex[] = "0123456789abcdef";
    uint64_t bits = hash->bytes * 8;
    unsigned char padding[128] = {0x80};
    size_t count = hash->used < 56 ? 56 - hash->used : 120 - hash->used;
    for (unsigned i = 0; i < 8; i++) padding[count + i] = (unsigned char)(bits >> (56 - 8*i));
    brane_sha256_update(hash, padding, count + 8);
    for (unsigned i = 0; i < 32; i++) {
        unsigned char value = (unsigned char)(hash->words[i/4] >> (24 - 8*(i%4)));
        output[2*i] = hex[value >> 4]; output[2*i+1] = hex[value & 15];
    }
    output[64] = '\0';
}
#endif
