// Memory safety of the engine guest's buffer-taking C exports, under ASan + UBSan (ported from
// history/fuzz-native/memsafety.cpp to the exports the engine guest calls today).
//
// Asserts ONE thing: no out-of-bounds access and no undefined behaviour, whatever the bytes. Return values are not
// asserted (a malformed transaction may be refused or parsed into nonsense; that is the differential's business).
// Each case runs in a FORKED child, classified as in the original:
//   exit 0                         ran without incident
//   SIGILL                         MiniReader's bounds check fired (__builtin_trap): fail-closed, CORRECT
//   SIGABRT + "terminate called"   an uncaught C++ exception (Core's deserialiser refusing bytes): the guest has no
//                                  unwinding, so it aborts too: fail-closed, not a finding
//   SIGABRT + "Assertion"          a C assert (Core builds only with assertions on, compat/assumptions.h): the guest
//                                  halts (abort), fail-closed; counted, and each distinct one printed as INFO
//   anything with "AddressSanitizer" / "runtime error" / "LeakSanitizer" in stderr, or any other death: a FINDING
//
// Inputs: real transactions (stdin, one hex per line: mkcorpus.py --txs), each truncated at every prefix, bit-flipped,
// byte-inserted/deleted, its counts and lengths rewritten to huge values; a minimal coinbase; random garbage; and the
// spent-coin (prevouts) blob likewise.
//
// usage: memsafety [iters-per-seed] [seed] [shard] [of] [garbage] < txs.hex
//   shard s of k (default 0 of 1) takes seed transactions s, s+k, s+2k, ... (the minimal coinbase is the last seed), so
//   k rounds with s = 0..k-1 cover every seed once; garbage (default 4 x iters) random cases run FIRST, so a round that
//   is cut short has still run them. A progress line every 250 seeds gives the count so far. SIGTERM / SIGINT (as from
//   `timeout`) stop the round at the next case boundary and print the summary with "INTERRUPTED" and how far it got
//   (exit 3), so a cut round is never mistaken for a covered one. A covered round ends with "COVERED: shard s of k".
// The long campaign of 02-04.12.2026 ran `memsafety 2000 <seed>` on all 10,485 seeds under `timeout 3h`: about 21.6 M
// cases a round at ~56 cases/s, so every round was cut after its first ~3% of seeds and none reached the garbage
// (engine/results/fuzz_long_3f300611, coverage gap 1). memsafety_rounds.sh sizes and shards the rounds.
#include <cstdio>
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <csignal>
#include <random>
#include <string>
#include <vector>
#include <unistd.h>
#include <sys/wait.h>
#include <sys/prctl.h>

extern "C" {
    uint32_t tx_wtxid_info(const uint8_t*, unsigned, uint8_t*);
    int      is_final_tx(const uint8_t*, unsigned, int64_t, int64_t);
    int      check_pow(const uint8_t*);
    int      check_bip34(const uint8_t*, unsigned, uint32_t);
    void     merkle_root(const uint8_t*, uint32_t, uint8_t*, uint8_t*);
    int64_t  coinbase_value(const uint8_t*, unsigned);
    int      is_coinbase_tx(const uint8_t*, unsigned);
    uint32_t tx_vin_count(const uint8_t*, unsigned);
    int64_t  tx_total_out(const uint8_t*, unsigned);
    int      tx_input_prevout_txid(const uint8_t*, unsigned, uint32_t, uint8_t*);
    int64_t  hz_weight_c(const uint8_t*, unsigned);
    int64_t  hz_coinbase_sigops_c(const uint8_t*, unsigned, uint32_t);
    uint32_t hz_indicated_height(const uint8_t*, unsigned);
    void     tx_wu_sigops(const uint8_t*, unsigned, int64_t*, int64_t*);
    uint32_t tx_out_leaves_mv(const uint8_t*, unsigned, uint32_t, uint32_t, uint32_t, uint8_t*, uint8_t*, uint32_t*, uint64_t*);
    int      check_witness_commitment(const uint8_t*, unsigned, const uint8_t*, uint32_t, uint32_t);
    int      hz_block_rules_c(const uint8_t*, const uint8_t*, unsigned, const uint8_t*, uint32_t, uint32_t, uint32_t, uint32_t, int64_t);
    int      tx_seqs_batch(const uint8_t*, unsigned, unsigned, const uint32_t*, uint32_t*, int32_t*);
    int      check_input_locks_batch(const uint8_t*, unsigned, unsigned, const uint32_t*, const uint32_t*, const uint32_t*,
                                     const uint32_t*, uint32_t, uint32_t, int32_t*);
    int      check_tx(const uint8_t*, unsigned, const uint8_t*, unsigned, int64_t*);
    int64_t  tx_full_sigops(const uint8_t*, unsigned, const uint8_t*, unsigned, unsigned);
    int      hz_tx_rules_c(const uint8_t*, unsigned, const uint8_t*, unsigned, unsigned, unsigned, const uint32_t*, const uint32_t*,
                           const uint32_t*, uint32_t, uint32_t, int64_t, uint32_t, uint32_t, int64_t*, int64_t*, int64_t*);
    int      verify_inputs_batch_once(const uint8_t*, unsigned, const uint8_t*, unsigned, unsigned, unsigned, const uint32_t*,
                                      const uint32_t*, const uint32_t*, const uint32_t*, int32_t*, uint8_t*, uint32_t*, int32_t*,
                                      uint8_t*, uint32_t*, const uint8_t*);
    int      verify_input(const uint8_t*, unsigned, unsigned, const uint8_t*, unsigned, unsigned, uint32_t, uint32_t, uint32_t, uint8_t*);
    void     hz_cache_reset();
}

static std::vector<uint8_t> unhex(const std::string& h) {
    std::vector<uint8_t> v; for (size_t i = 0; i + 1 < h.size(); i += 2) v.push_back((uint8_t)std::stoul(h.substr(i, 2), nullptr, 16)); return v;
}
static void put_csize(std::vector<uint8_t>& o, uint64_t n) {
    if (n < 253) o.push_back((uint8_t)n);
    else if (n <= 0xffff) { o.push_back(253); o.push_back(n & 0xff); o.push_back((n >> 8) & 0xff); }
    else { o.push_back(254); for (int i = 0; i < 4; i++) o.push_back((n >> (8 * i)) & 0xff); }
}
// a spent-coin blob for n inputs: count, then value(8) + compactsize(spk) + spk
static std::vector<uint8_t> prevouts(std::mt19937_64& rng, unsigned n) {
    static const uint8_t spks[][40] = {
        {0x76, 0xa9, 0x14}, {0x00, 0x14}, {0x51, 0x20}, {0xa9, 0x14}, {0x00, 0x20}, {0x6a}, {0xac}, {0x51}};
    static const unsigned lens[] = {25, 22, 34, 23, 34, 1, 1, 1};
    std::vector<uint8_t> o; put_csize(o, n);
    for (unsigned i = 0; i < n; i++) {
        uint64_t v = rng() % 2100000000000000ULL; for (int k = 0; k < 8; k++) o.push_back((uint8_t)(v >> (8 * k)));
        unsigned t = rng() % 8; put_csize(o, lens[t]);
        for (unsigned k = 0; k < lens[t]; k++) o.push_back(k < 3 && spks[t][k] ? spks[t][k] : (uint8_t)rng());
    }
    return o;
}

static long clean = 0, trapped = 0, threw = 0, asserted = 0, findings = 0, calls = 0;
static volatile sig_atomic_t stop_now = 0;   // SIGTERM / SIGINT: finish the current case, then the summary
static void on_stop(int) { stop_now = 1; }
#include <set>
static std::set<std::string> assert_msgs;
static std::mt19937_64* G;

// every export, on (p, n) as the transaction and (q, m) as the spent coins
static void hammer_inner(const uint8_t* p, unsigned n, const uint8_t* q, unsigned m, uint64_t sel) {
    std::mt19937_64 r(sel);
    uint8_t o32[32], sp32[32] = {0}, m8 = 0; int64_t a = 0, b = 0, c = 0;
    const unsigned k = 1 + (unsigned)(r() % 4);
    std::vector<uint32_t> idx(k), ch(k), cb(k), mtp(k), seqs(k); std::vector<int32_t> res(k);
    for (unsigned i = 0; i < k; i++) { idx[i] = (uint32_t)(r() % 6); ch[i] = (uint32_t)(r() % 900000); cb[i] = (uint32_t)(r() % 4); mtp[i] = 1231006505u + (uint32_t)(r() % 600000000); }
    std::vector<uint8_t> leaves(32 * (size_t)(n + 8)); std::vector<uint32_t> vouts(n + 8); std::vector<uint64_t> vals(n + 8);
    int32_t ver = 0; uint32_t hw = 0;
    const uint32_t flags = (uint32_t)r() & 0x1ffff;
    switch (sel % 22) {   // one export per case: a trap in one must not hide another
        case 0: tx_wtxid_info(p, n, o32); break;
        case 1: is_final_tx(p, n, (int64_t)(r() % 900000), 1231006505 + (int64_t)(r() % 600000000)); break;
        case 2: check_bip34(p, n, 227931 + (uint32_t)(r() % 700000)); break;
        case 3: coinbase_value(p, n); break;
        case 4: is_coinbase_tx(p, n); break;
        case 5: tx_vin_count(p, n); break;
        case 6: tx_total_out(p, n); break;
        case 7: tx_input_prevout_txid(p, n, (uint32_t)(r() % 6), o32); break;
        case 8: hz_weight_c(p, n); break;
        case 9: hz_coinbase_sigops_c(p, n, flags); break;
        case 10: hz_indicated_height(p, n); break;
        case 11: tx_wu_sigops(p, n, &a, &b); break;
        case 12: tx_out_leaves_mv(p, n, (uint32_t)(r() % 900000), (uint32_t)(r() % 2), 1231006505u, leaves.data(), o32, vouts.data(), vals.data()); break;
        case 13: check_witness_commitment(p, n, q, m / 32, (uint32_t)(r() % 2)); break;
        case 14: if (m >= 80) hz_block_rules_c(q, p, n, q, m / 32, (uint32_t)(r() % 2), (uint32_t)(r() % 900000), 1231006505u, (int64_t)(r() % 4000000)); break;
        case 15: tx_seqs_batch(p, n, k, idx.data(), seqs.data(), &ver); break;
        case 16: check_input_locks_batch(p, n, k, idx.data(), ch.data(), cb.data(), mtp.data(), 900000, 1700000000, res.data()); break;
        case 17: check_tx(p, n, q, m, &a); break;
        case 18: tx_full_sigops(p, n, q, m, flags); break;
        case 19: hz_tx_rules_c(p, n, q, m, (unsigned)(r() % 4), k, ch.data(), cb.data(), mtp.data(), 900000, 1700000000, 1700000000, flags, 1, &a, &b, &c); break;
        case 20: for (auto& x : sp32) x = (uint8_t)r();   // a claimed sha_scriptpubkeys (hazync#816), its own buffer
                 verify_inputs_batch_once(p, n, q, m, flags, k, idx.data(), ch.data(), cb.data(), mtp.data(), res.data(), leaves.data(),
                                          seqs.data(), &ver, o32, &hw, (r() & 1) ? sp32 : nullptr); break;   // a split run's sha_scriptpubkeys, or none
        default: verify_input(p, n, (unsigned)(r() % 4), q, m, flags, ch[0], cb[0], mtp[0], o32); break;
    }
    if (n >= 80) { check_pow(p); merkle_root(p, n / 32, o32, &m8); }
    ++calls;
}

static void run_forked(const std::vector<uint8_t>& t, const std::vector<uint8_t>& pv, uint64_t sel) {
    int fd[2];
    if (pipe(fd) != 0) { ++findings; return; }
    std::fflush(nullptr);
    pid_t pid = fork();
    if (pid == 0) {
        std::signal(SIGTERM, SIG_IGN); std::signal(SIGINT, SIG_IGN);   // the round's stop signal is the parent's business
        close(fd[0]); dup2(fd[1], 2); close(fd[1]);
        prctl(PR_SET_DUMPABLE, 0, 0, 0, 0);   // a child that traps or aborts must not be handed to the crash reporter (apport): not dumpable
        // exact-size heap copies, so ASan sees the true end of each buffer
        uint8_t* p = (uint8_t*)std::malloc(t.size() ? t.size() : 1); if (!t.empty()) std::memcpy(p, t.data(), t.size());
        uint8_t* q = (uint8_t*)std::malloc(pv.size() ? pv.size() : 1); if (!pv.empty()) std::memcpy(q, pv.data(), pv.size());
        hz_cache_reset();
        hammer_inner(p, (unsigned)t.size(), q, (unsigned)pv.size(), sel);
        _exit(0);
    }
    close(fd[1]);
    std::string err; char buf[4096]; ssize_t rd;
    while ((rd = read(fd[0], buf, sizeof buf)) > 0) err.append(buf, (size_t)rd);
    close(fd[0]);
    int st = 0; waitpid(pid, &st, 0);
    if (WIFEXITED(st) && WEXITSTATUS(st) == 0) { ++clean; return; }
    if (WIFSIGNALED(st) && WTERMSIG(st) == SIGILL) { ++trapped; return; }
    const bool san = err.find("AddressSanitizer") != std::string::npos || err.find("runtime error") != std::string::npos
                  || err.find("LeakSanitizer") != std::string::npos;
    if (!san && err.find("terminate called") != std::string::npos) { ++threw; return; }
    if (!san && WIFSIGNALED(st) && WTERMSIG(st) == SIGABRT && err.find("Assertion") != std::string::npos) {
        ++asserted;
        const size_t a = err.find("Assertion"); std::string m = err.substr(a, err.find('\n', a) - a);
        if (assert_msgs.insert(m + " [export " + std::to_string(sel % 22) + "]").second)
            std::printf("  INFO assert (fail-closed), export %llu: %s\n", (unsigned long long)(sel % 22), m.c_str());
        return;
    }
    ++findings;
    std::string tx; for (size_t i = 0; i < t.size() && i < 400; i++) { char h[3]; std::snprintf(h, 3, "%02x", t[i]); tx += h; }
    std::printf("  FINDING export %llu, tx %zu B (%s%s), prevouts %zu B: %s\n", (unsigned long long)(sel % 22), t.size(), tx.c_str(),
                t.size() > 400 ? "..." : "", pv.size(), err.empty() ? "(no stderr)" : err.substr(0, 600).c_str());
}

static std::vector<uint8_t> mutate(const std::vector<uint8_t>& b, std::mt19937_64& rng) {
    auto t = b;
    switch (rng() % 7) {
        case 0: if (!t.empty()) t[rng() % t.size()] ^= (uint8_t)(1u << (rng() % 8)); break;
        case 1: if (!t.empty()) t.resize(rng() % t.size()); break;
        case 2: t.insert(t.begin() + (t.empty() ? 0 : rng() % t.size()), (uint8_t)rng()); break;
        case 3: if (!t.empty()) t.erase(t.begin() + rng() % t.size()); break;
        case 4: if (t.size() > 8) { size_t at = rng() % (t.size() - 4); const uint8_t big[][5] = {{0xfd, 0xff, 0xff}, {0xfe, 0xff, 0xff, 0xff, 0x7f}, {0xff}, {0xfd, 0xfc, 0x00}, {0xfe, 0x00, 0x00, 0x00, 0x02}};
                    const auto& g = big[rng() % 5]; for (int i = 0; i < 5 && at + i < t.size(); i++) t[at + i] = g[i]; } break;   // huge or non-canonical sizes
        case 5: for (int i = 0, k = 1 + (int)(rng() % 8); i < k && !t.empty(); i++) t[rng() % t.size()] = (uint8_t)rng(); break;
        default: if (t.size() > 6) { t[4] = 0; t[5] = (uint8_t)(rng() % 4); } break;   // the segwit marker / flag
    }
    return t;
}

static void summary(const char* how) {
    std::printf("\n%ld cases: %ld clean, %ld trapped (bounds check), %ld threw (uncaught exception), %ld asserted, %ld SANITIZER/OTHER FINDINGS\n",
                clean + trapped + threw + asserted + findings, clean, trapped, threw, asserted, findings);
    std::printf("  trapped, threw and asserted are fail-closed: in the guest each aborts, so no proof.\n%s\n", how);
    std::fflush(nullptr);
}

int main(int argc, char** argv) {
    const unsigned long iters = argc > 1 ? std::strtoul(argv[1], nullptr, 10) : 200;
    std::mt19937_64 rng(argc > 2 ? std::strtoull(argv[2], nullptr, 16) : 0xC0FFEE);
    const unsigned long shard = argc > 3 ? std::strtoul(argv[3], nullptr, 10) : 0;
    const unsigned long of = argc > 4 ? std::strtoul(argv[4], nullptr, 10) : 1;
    const unsigned long garbage = argc > 5 ? std::strtoul(argv[5], nullptr, 10) : iters * 4;
    if (of == 0 || shard >= of) { std::fprintf(stderr, "memsafety: shard %lu of %lu\n", shard, of); return 2; }
    G = &rng;
    struct sigaction sa {}; sa.sa_handler = on_stop; sa.sa_flags = SA_RESTART; sigemptyset(&sa.sa_mask);   // SA_RESTART: a pending read or waitpid on a child is not cut
    sigaction(SIGTERM, &sa, nullptr); sigaction(SIGINT, &sa, nullptr);
    std::vector<std::vector<uint8_t>> seeds;
    char line[1 << 20];
    while (std::fgets(line, sizeof line, stdin)) { std::string s(line); while (!s.empty() && (s.back() == '\n' || s.back() == '\r')) s.pop_back(); if (!s.empty()) seeds.push_back(unhex(s)); }
    // a minimal coinbase (BIP34 height push) as one more seed
    seeds.push_back({0x01,0,0,0, 0x01, 0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0, 0xff,0xff,0xff,0xff,
                     0x04, 0x03, 0x5b, 0x79, 0x03, 0xff,0xff,0xff,0xff, 0x01, 0,0xf2,0x05,0x2a,1,0,0,0, 0x01, 0x51, 0,0,0,0});
    const size_t mine = seeds.size() > shard ? (seeds.size() - shard + of - 1) / of : 0;
    char how[256];
    std::printf("== %zu seed transactions, shard %lu of %lu: %zu of them, %lu mutants each; %lu garbage cases; every export ==\n",
                seeds.size(), shard, of, mine, iters, garbage);
    std::printf("== random garbage ==\n");
    for (unsigned long i = 0; i < garbage; i++) {
        if (stop_now) { std::snprintf(how, sizeof how, "INTERRUPTED in the garbage section: %lu of %lu garbage cases, 0 of %zu seeds", i, garbage, mine); summary(how); return findings ? 1 : 3; }
        std::vector<uint8_t> t(rng() % 400); for (auto& b : t) b = (uint8_t)rng();
        std::vector<uint8_t> pv(rng() % 200); for (auto& b : pv) b = (uint8_t)rng();
        run_forked(t, pv, rng());
    }
    std::printf("== seed transactions ==\n");
    size_t done = 0;
    for (size_t si = shard; si < seeds.size(); si += of) {
        const auto& s = seeds[si];
        for (unsigned n = 0; n <= s.size() && !stop_now; n += 1 + (unsigned)(s.size() / 64)) run_forked(std::vector<uint8_t>(s.begin(), s.begin() + n), prevouts(rng, 1 + (unsigned)(rng() % 3)), rng());
        for (unsigned long i = 0; i < iters && !stop_now; i++) {
            auto t = mutate(s, rng);
            auto pv = prevouts(rng, 1 + (unsigned)(rng() % 4));
            if (rng() % 4 == 0) pv = mutate(pv, rng);
            run_forked(rng() % 8 ? t : s, pv, rng());
        }
        if (stop_now) { std::snprintf(how, sizeof how, "INTERRUPTED at seed %zu of %zu (index %zu; garbage done: %lu)", done + 1, mine, si, garbage); summary(how); return findings ? 1 : 3; }
        if (++done % 250 == 0) { std::printf("  progress: %zu of %zu seeds, %ld cases, %ld findings\n", done, mine, clean + trapped + threw + asserted + findings, findings); std::fflush(nullptr); }
    }
    std::snprintf(how, sizeof how, "COVERED: shard %lu of %lu, %zu of %zu seeds, %lu garbage cases", shard, of, done, seeds.size(), garbage);
    summary(how);
    return findings ? 1 : 0;
}
