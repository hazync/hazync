/* test_engine.c <swiftsync-verify/tests/data/engine200>: swiftsync_verify_engine_facts on the engine chain's proof of
 * block 200, a coin fact on it, and refusals (engine/VERIFIER.md).
 *   cargo build --release && cc -O2 -Iinclude test_engine.c target/release/libswiftsync_verify.a \
 *     -lpthread -ldl -lm -o test_engine && ./test_engine ../swiftsync-verify/tests/data/engine200 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "swiftsync_verify.h"

static uint8_t* rd(const char* dir, const char* name, size_t* n) {
    char p[4096]; snprintf(p, sizeof p, "%s/%s", dir, name);
    FILE* f = fopen(p, "rb"); if (!f) { perror(p); exit(2); }
    fseek(f, 0, SEEK_END); long len = ftell(f); fseek(f, 0, SEEK_SET);
    uint8_t* b = malloc(len + 1); if (fread(b, 1, len, f) != (size_t)len) exit(2); fclose(f);
    b[len] = 0; *n = len; return b;
}
static int bad = 0;
static void want(const char* name, int got, int want_rc, const char* msg) {
    int ok = got == want_rc; bad += !ok;
    printf("%s %-36s rc %d (want %d) %.110s\n", ok ? "ok  " : "BAD ", name, got, want_rc, msg);
}
int main(int argc, char** argv) {
    if (argc != 2) { fprintf(stderr, "usage: %s <engine200 dir>\n", argv[0]); return 2; }
    size_t pn, vn, hn, cn, idn;
    uint8_t *proof = rd(argv[1], "proof.hze", &pn), *vk = rd(argv[1], "vk.bin", &vn);
    char *pinhex = (char*)rd(argv[1], "vk.sha256", &hn), *coin = (char*)rd(argv[1], "coin_spent_8.json", &cn);
    char *id = (char*)rd(argv[1], "image_id", &idn);
    for (size_t i = 0; i < idn; i++) if (id[i] == '\n') id[i] = 0;
    uint8_t pin[32]; for (int i = 0; i < 32; i++) sscanf(pinhex + 2 * i, "%2hhx", &pin[i]);
    char facts[16384]; snprintf(facts, sizeof facts, "{\"coins\": [%s]}", coin);
    char msg[512]; swiftsync_result out; uint64_t now = 1790000000;
    msg[0] = 0; int rc = swiftsync_verify_engine_facts(proof, pn, SWIFTSYNC_IMG_PRODUCT, now, id, NULL, vk, vn, pin, NULL, NULL, &out, msg, sizeof msg);
    want("block 200 (demo: low work)", rc, SWIFTSYNC_VERIFY_DEMO, msg);
    if (rc == SWIFTSYNC_VERIFY_DEMO) printf("     height %u profile 0x%x coins %llu\n", out.height, out.profile, (unsigned long long)out.utxo_leaves);
    msg[0] = 0; rc = swiftsync_verify_engine_facts(proof, pn, SWIFTSYNC_IMG_PRODUCT, now, id, NULL, vk, vn, pin, facts, NULL, &out, msg, sizeof msg);
    want("+ coin fact: block 9's coinbase spent", rc, SWIFTSYNC_VERIFY_DEMO, msg);
    /* the same fact with its spender changed (block 170 -> 171): must FAIL, so the fact is really checked */
    char* sp = strstr(facts, "170"); if (!sp) { printf("BAD  no 170 in the fact\n"); return 1; }
    sp[2] = '1';
    msg[0] = 0; want("+ coin fact with another spender", swiftsync_verify_engine_facts(proof, pn, SWIFTSYNC_IMG_PRODUCT, now, id, NULL, vk, vn, pin, facts, NULL, &out, msg, sizeof msg), SWIFTSYNC_VERIFY_FAIL, msg);
    /* the tip source (expect): under DEMO (200 blocks, low work) a tip on the source's chain leaves DEMO, one that is not
     * is FAIL, a malformed one FAIL. The other verdicts need a chain past the minimum work: swiftsync-verify's
     * tests/engine.rs tip_verdicts_on_the_real_proof. */
    sp[2] = '0';
    const char* T = "000000008f1a7008320c16b8402b7f11e82951f44ca2663caf6860ab2eeef320";
    char e[160];
    struct { const char* name; const char* fmt; int rc; } tips[] = {
        {"expect: block 200 of your chain (bare: no tip height)", "200:%s", SWIFTSYNC_VERIFY_DEMO},
        {"expect: block 200 and your tip at 200", "200:%s@200", SWIFTSYNC_VERIFY_DEMO},
        {"expect: in the chain, 12 behind", "200:%s@212", SWIFTSYNC_VERIFY_DEMO},
        {"expect: another block at 200", "200:%.63s1", SWIFTSYNC_VERIFY_FAIL},
        {"expect: a chain that ends at 199", "@199%.0s", SWIFTSYNC_VERIFY_FAIL},
        {"expect: malformed", "200:%.10s", SWIFTSYNC_VERIFY_FAIL},
    };
    for (size_t i = 0; i < sizeof tips / sizeof tips[0]; i++) {
        snprintf(e, sizeof e, tips[i].fmt, T);
        msg[0] = 0; want(tips[i].name, swiftsync_verify_engine_facts(proof, pn, SWIFTSYNC_IMG_PRODUCT, now, id, NULL, vk, vn, pin, NULL, e, &out, msg, sizeof msg), tips[i].rc, msg);
    }
    msg[0] = 0; want("+ coin fact, expect: block 200 of your chain", swiftsync_verify_engine_facts(proof, pn, SWIFTSYNC_IMG_PRODUCT, now, id, NULL, vk, vn, pin, facts, "200:000000008f1a7008320c16b8402b7f11e82951f44ca2663caf6860ab2eeef320", &out, msg, sizeof msg), SWIFTSYNC_VERIFY_DEMO, msg);
    /* SWIFTSYNC_IMG_OWN (0x80, 29.11.2026): you built the image you name yourself. Without it a caller-named image caps
     * the code at DEMO, with it the codes are a published image's; this proof is DEMO either way (low work), so the bit
     * is accepted and leaves DEMO, a tip off your chain FAIL (the capped codes: tests/engine.rs
     * tip_verdicts_on_the_real_proof), and msg names the bit when it is absent. */
    msg[0] = 0; want("own image bit: block 200 (demo: low work)", swiftsync_verify_engine_facts(proof, pn, SWIFTSYNC_IMG_PRODUCT | SWIFTSYNC_IMG_OWN, now, id, NULL, vk, vn, pin, NULL, NULL, &out, msg, sizeof msg), SWIFTSYNC_VERIFY_DEMO, msg);
    snprintf(e, sizeof e, "200:%s@212", T);
    msg[0] = 0; want("own image bit, 12 behind", swiftsync_verify_engine_facts(proof, pn, SWIFTSYNC_IMG_PRODUCT | SWIFTSYNC_IMG_OWN, now, id, NULL, vk, vn, pin, NULL, e, &out, msg, sizeof msg), SWIFTSYNC_VERIFY_DEMO, msg);
    snprintf(e, sizeof e, "200:%.63s1", T);
    msg[0] = 0; want("own image bit, another block at 200", swiftsync_verify_engine_facts(proof, pn, SWIFTSYNC_IMG_PRODUCT | SWIFTSYNC_IMG_OWN, now, id, NULL, vk, vn, pin, NULL, e, &out, msg, sizeof msg), SWIFTSYNC_VERIFY_FAIL, msg);
    msg[0] = 0; want("own image bit + an unknown network", swiftsync_verify_engine_facts(proof, pn, 7 | SWIFTSYNC_IMG_OWN, now, id, NULL, vk, vn, pin, NULL, NULL, &out, msg, sizeof msg), SWIFTSYNC_VERIFY_FAIL, msg);
    uint8_t pin2[32]; memcpy(pin2, pin, 32); pin2[0] ^= 1;
    msg[0] = 0; want("another pin", swiftsync_verify_engine_facts(proof, pn, SWIFTSYNC_IMG_PRODUCT, now, id, NULL, vk, vn, pin2, NULL, NULL, &out, msg, sizeof msg), SWIFTSYNC_VERIFY_FAIL, msg);
    proof[pn - 40] ^= 1;
    msg[0] = 0; want("journal bit flipped", swiftsync_verify_engine_facts(proof, pn, SWIFTSYNC_IMG_PRODUCT, now, id, NULL, vk, vn, pin, NULL, NULL, &out, msg, sizeof msg), SWIFTSYNC_VERIFY_FAIL, msg);
    proof[pn - 40] ^= 1;
    msg[0] = 0; want("no key", swiftsync_verify_engine_facts(proof, pn, SWIFTSYNC_IMG_PRODUCT, now, id, NULL, NULL, 0, pin, NULL, NULL, &out, msg, sizeof msg), SWIFTSYNC_VERIFY_FAIL, msg);
    /* swiftsync_verify takes the published image's built-in key (since the freeze, 01.12.2026): DEMO (low work) */
    msg[0] = 0; want("engine proof to swiftsync_verify", swiftsync_verify(proof, pn, SWIFTSYNC_IMG_PRODUCT, now, id, NULL, &out, msg, sizeof msg), SWIFTSYNC_VERIFY_DEMO, msg);
    printf(bad ? "ENGINE_C_FAILED\n" : "ENGINE_C_OK\n");
    return bad != 0;
}
