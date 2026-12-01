// Real-vector check (ported from history/fuzz-native/realvector.cpp to the engine guest's C/C++): every input of the
// real mainnet blocks in the repo's fixtures must verify through the engine's verify_input, with the script flags the
// engine's own hz_block_flags_c gives the block, and every block header must pass the engine's check_pow. These blocks
// are in the chain: Bitcoin's consensus already ruled every input valid, so no node is needed to adjudicate.
//
// Signatures go through the engine's libsecp with the batch hooks compiled in, answered by the shipped
// batch_ecdsa_ovm.rs on its DIRECT path (no hints; hooks/), and keys are lifted through hz_fe_sqrt: the engine's own
// signature path, natively.
//
// Negative control: flip one byte (8 positions) of each spending transaction; a large share must stop verifying, or
// verify_input is not discriminating (a flip in a part the sighash does not cover, or in another input's scriptSig,
// legitimately survives: see the original's notes). Each flip runs in a forked child (a refused parse traps: SIGILL).
//
// stdin (mkcorpus.py): "#B <height> <header hex> <block hash hex, internal order>" then one line per spending tx:
//   rawhex \t ninputs \t value,spkhex,coin_height,coin_is_coinbase,coin_mtp \t ...
#include <cstdio>
#include <cstdint>
#include <cstring>
#include <cstdlib>
#include <string>
#include <vector>
#include <unistd.h>
#include <sys/wait.h>
#include <sys/prctl.h>
#include <fcntl.h>
#include <csignal>

extern "C" int verify_input(const uint8_t*, unsigned, unsigned, const uint8_t*, unsigned, unsigned, uint32_t, uint32_t, uint32_t, uint8_t*);
extern "C" uint32_t hz_block_flags_c(uint32_t height, const uint8_t* block_hash);
extern "C" int check_pow(const uint8_t* header);
extern "C" void hz_cache_reset();

// verify_input returns 1 for valid and -(ScriptError)-1 for invalid (the original's polarity note).
static inline bool script_ok(int r) { return r == 1; }
static inline bool script_bad(int r) { return r < 0; }
static std::vector<uint8_t> unhex(const std::string& h) {
    std::vector<uint8_t> v; v.reserve(h.size() / 2);
    for (size_t i = 0; i + 1 < h.size(); i += 2) v.push_back((uint8_t)std::stoul(h.substr(i, 2), nullptr, 16));
    return v;
}
static void put_csize(std::vector<uint8_t>& o, uint64_t n) {
    if (n < 253) o.push_back((uint8_t)n);
    else if (n <= 0xffff) { o.push_back(253); o.push_back(n & 0xff); o.push_back((n >> 8) & 0xff); }
    else { o.push_back(254); for (int i = 0; i < 4; i++) o.push_back((n >> (8 * i)) & 0xff); }
}
struct Prevout { int64_t value; std::vector<uint8_t> spk; uint32_t h, cb, mtp; };
static std::vector<uint8_t> ser_prevouts(const std::vector<Prevout>& ps) {
    std::vector<uint8_t> o; put_csize(o, ps.size());
    for (const auto& p : ps) {
        for (int i = 0; i < 8; i++) o.push_back((uint8_t)((uint64_t)p.value >> (8 * i)));
        put_csize(o, p.spk.size()); o.insert(o.end(), p.spk.begin(), p.spk.end());
    }
    return o;
}
static std::vector<std::string> split(const std::string& s, char c) {
    std::vector<std::string> f; size_t a = 0, b;
    while ((b = s.find(c, a)) != std::string::npos) { f.push_back(s.substr(a, b - a)); a = b + 1; }
    f.push_back(s.substr(a)); return f;
}

int main() {
    long blocks = 0, pow_ok = 0, inputs = 0, ok = 0, bad = 0, negatives = 0, negcaught = 0, negflips = 0, negrefused = 0;
    uint32_t flags = 0;
    static char buf[1 << 24];
    while (std::fgets(buf, sizeof buf, stdin)) {
        std::string line = buf;
        while (!line.empty() && (line.back() == '\n' || line.back() == '\r')) line.pop_back();
        if (line.empty()) continue;
        if (line[0] == '#') {
            auto f = split(line, ' ');
            uint32_t height = (uint32_t)std::stoul(f[1]);
            auto hdr = unhex(f[2]); auto hash = unhex(f[3]);
            flags = hz_block_flags_c(height, hash.data());
            int pw = check_pow(hdr.data());
            ++blocks; if (pw == 1) ++pow_ok; else std::printf("  FAIL block %u: check_pow -> %d\n", height, pw);
            std::printf("  block %u: script flags 0x%x, check_pow %d\n", height, flags, pw);
            continue;
        }
        auto f = split(line, '\t');
        if (f.size() < 3) continue;
        auto raw = unhex(f[0]);
        std::vector<Prevout> ps;
        for (size_t i = 2; i < f.size(); ++i) {
            auto g = split(f[i], ',');
            if (g.size() < 5) continue;
            ps.push_back({std::stoll(g[0]), unhex(g[1]), (uint32_t)std::stoul(g[2]), (uint32_t)std::stoul(g[3]), (uint32_t)std::stoul(g[4])});
        }
        if (ps.empty()) continue;
        auto pser = ser_prevouts(ps);
        hz_cache_reset();
        for (unsigned i = 0; i < ps.size(); ++i) {
            uint8_t leaf[32];
            int r = verify_input(raw.data(), (unsigned)raw.size(), i, pser.data(), (unsigned)pser.size(), flags, ps[i].h, ps[i].cb, ps[i].mtp, leaf);
            ++inputs;
            if (script_ok(r)) ++ok; else { ++bad; if (bad <= 10) std::printf("  FAIL input %u of a %zu-byte tx returned %d\n", i, raw.size(), r); }
        }
        if (raw.size() > 80) {
            int tried = 0, refused = 0;
            for (int k = 1; k <= 8; ++k) {
                auto b = raw; b[(raw.size() * k) / 9] ^= 0x01;
                std::fflush(nullptr);
                pid_t pid = fork();
                if (pid == 0) {
                    prctl(PR_SET_DUMPABLE, 0, 0, 0, 0);   // a child that traps or aborts must not be handed to the crash reporter (apport): not dumpable
                    { int dn = open("/dev/null", O_WRONLY); if (dn >= 0) dup2(dn, 2); }
                    hz_cache_reset();
                    uint8_t leaf[32];
                    int r = verify_input(b.data(), (unsigned)b.size(), 0, pser.data(), (unsigned)pser.size(), flags, ps[0].h, ps[0].cb, ps[0].mtp, leaf);
                    _exit(script_bad(r) ? 1 : 0);
                }
                int st = 0; waitpid(pid, &st, 0); ++tried;
                if (WIFSIGNALED(st) && (WTERMSIG(st) == SIGILL || WTERMSIG(st) == SIGABRT)) ++refused;   // trap / uncaught throw: fail-closed
                else if (WIFEXITED(st) && WEXITSTATUS(st) == 1) ++refused;
            }
            ++negatives; if (refused > 0) ++negcaught; negflips += tried; negrefused += refused;
        }
    }
    std::printf("\n  %ld blocks: %ld headers pass check_pow\n", blocks, pow_ok);
    std::printf("  %ld real mainnet inputs: %ld verified, %ld REJECTED\n", inputs, ok, bad);
    std::printf("  negative control: %ld mutated transactions, %ld with at least one flip refused; %ld of %ld flips refused (%.0f%%)\n",
                negatives, negcaught, negrefused, negflips, negflips ? 100.0 * negrefused / negflips : 0.0);
    if (inputs == 0) { std::printf("  no inputs tested: the corpus did not load\n"); return 2; }
    if (negflips && (double)negrefused / negflips < 0.50) { std::printf("  only %.0f%% of flips refused: not discriminating\n", 100.0 * negrefused / negflips); return 1; }
    return (bad || pow_ok != blocks) ? 1 : 0;
}
