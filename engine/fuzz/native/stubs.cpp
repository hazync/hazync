// Symbols Core's TUs reference on code paths the engine guest never runs (the guest's link drops those sections;
// a native shared library keeps them). Each aborts: reaching one here would be a finding, not a quiet answer.
//   - sha256_sse4::Transform: only SHA256AutoDetect selects it, and nothing calls SHA256AutoDetect (the engine's
//     Transform is core-0201's zkvm_sha256_impl path, hooks/lib.rs here);
//   - public-key recovery and ElligatorSwift (pubkey.cpp's RecoverCompact / EllSwiftPubKey::Decode): the engine's libsecp
//     is built without those modules, as the guest's (engine/guest/build.rs).
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
static void never(const char* f) { std::fprintf(stderr, "native stub reached: %s\n", f); std::abort(); }
namespace sha256_sse4 { void Transform(uint32_t*, const unsigned char*, size_t) { never("sha256_sse4::Transform"); } }
extern "C" {
int secp256k1_ecdsa_recoverable_signature_parse_compact() { never("secp256k1_ecdsa_recoverable_signature_parse_compact"); return 0; }
int secp256k1_ecdsa_recover() { never("secp256k1_ecdsa_recover"); return 0; }
int secp256k1_ellswift_decode() { never("secp256k1_ellswift_decode"); return 0; }
}
