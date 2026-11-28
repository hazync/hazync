/* The two callbacks USE_EXTERNAL_DEFAULT_CALLBACKS asks for (the guest's come from its main.rs): on the host they abort,
 * as libsecp's own defaults do. Nothing in the differential test passes an illegal argument. */
#include <stdio.h>
#include <stdlib.h>
void secp256k1_default_illegal_callback_fn(const char* str, void* data) { (void)data; fprintf(stderr, "[engine libsecp] illegal argument: %s\n", str); abort(); }
void secp256k1_default_error_callback_fn(const char* str, void* data) { (void)data; fprintf(stderr, "[engine libsecp] internal error: %s\n", str); abort(); }
