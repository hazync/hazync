# The build image for the RELEASE verifier CLIs: the libzync verifier (swiftsync-verify) for x86_64 and aarch64 and
# every zAPP CLI for x86_64 (scripts/release-assets.txt: hazync-verify-x86_64-linux-gnu, hazync-verify-aarch64,
# hazync-zapp-<name>-x86_64-linux-gnu). reproduce/verifiers-release.sh runs the build in it from `git archive` of a
# commit, at fixed paths, so two builds of one commit give the same bytes (reproduce/verifiers.expected).
#
#   reproduce/verifiers-release.sh [--out DIR] [--rev REV]   # builds this image if it is missing
#
# Pinned here (Fable f3 #4, 30.11.2026; the build used to take IMAGE and HAZYNC_VERIFIER_TOOLCHAIN from the shell):
#   - ubuntu:22.04 by digest: glibc 2.35, whose binaries need GLIBC_2.34 at most, the hosts' floor
#     (scripts/check-glibc-floor.sh; the same image as reproduce/hzengine.Dockerfile and prover/build-release.sh). Its
#     apt packages (gcc 11, the aarch64 cross gcc: they compile the cc-crate C code, libsecp among it) from the same
#     dated snapshot as hzengine.Dockerfile;
#   - Rust 1.99.0 (the toolchain the wasm builds pin) as its four component archives, each by SHA-256 from the
#     channel manifest channel-rust-1.99.0.toml (itself SHA-256 ce6dddc8...): rustc, cargo, rust-std for x86_64 and
#     for aarch64. No rustup: what is installed is exactly those bytes.
# The checkout pins the rest: each crate's Cargo.lock (cargo --locked), OpenVM v2.1.0 and stark-backend v2.1.0 by
# commit in those locks.
FROM ubuntu:22.04@sha256:0e0a0fc6d18feda9db1590da249ac93e8d5abfea8f4c3c0c849ce512b5ef8982
ARG APT_SNAPSHOT=20261101T000000Z
ARG RUST_DIST=https://static.rust-lang.org/dist/2026-10-01
ARG RUSTC_ARCHIVE=rustc-1.99.0-x86_64-unknown-linux-gnu.tar.xz
ARG RUSTC_SHA256=77171ba2a0345fdf2abc4fedda55d6de078dae7a68527c28be8c77dcc9604bd5
ARG CARGO_ARCHIVE=cargo-1.99.0-x86_64-unknown-linux-gnu.tar.xz
ARG CARGO_SHA256=d7674918d28093097614cd9728b6ca60db9ea3038f640f0bd1e9a4188c7568ce
ARG STD_X86_64_ARCHIVE=rust-std-1.99.0-x86_64-unknown-linux-gnu.tar.xz
ARG STD_X86_64_SHA256=3e58dff2d0b72196b5ea4e90536e174d400de88564a52694686b81e091169933
ARG STD_AARCH64_ARCHIVE=rust-std-1.99.0-aarch64-unknown-linux-gnu.tar.xz
ARG STD_AARCH64_SHA256=1cf7e2ef58ed1cfa6f1adea18e155cbf254c1951f39e5f5e3376879f55fd64a4
ENV DEBIAN_FRONTEND=noninteractive \
    HOME=/root \
    CARGO_HOME=/root/.cargo \
    PATH=/usr/local/rust/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
# apt and every download retry (a transient mirror error), and apt gives up on a stalled connection after 120 s (the
# snapshot service answered 500/503 and left a download hanging for minutes, 30.11.2026); neither changes a fetched byte.
# The snapshot also refused a burst of parallel downloads (503 on a dozen packages at once, the whole install failed
# three times in a row, 30.11.2026), so apt fetches one file at a time, an index it could not fetch is an error (not a
# silently partial list), and update and install are retried as a whole with a pause: the .debs already fetched stay
# in apt's archive cache, so each try fetches only what is missing. The first step, ca-certificates from the plain
# archive (to reach the snapshot over https), is retried the same way: it had no retry of its own (30.11.2026).
RUN printf 'Acquire::Retries "5";\nAcquire::http::Timeout "120";\nAcquire::https::Timeout "120";\nAcquire::Queue-Mode "access";\n' > /etc/apt/apt.conf.d/80-retries \
 && ok=0 && for i in 1 2 3 4 5 6 7 8 9 10; do \
      apt-get update --error-on=any \
      && apt-get install -y --no-install-recommends ca-certificates \
      && { ok=1; break; }; echo "apt (archive) try $i failed; again in 60 s"; sleep 60; \
    done && [ "$ok" = 1 ] \
 && printf 'deb https://snapshot.ubuntu.com/ubuntu/%s/ jammy main universe\ndeb https://snapshot.ubuntu.com/ubuntu/%s/ jammy-updates main universe\ndeb https://snapshot.ubuntu.com/ubuntu/%s/ jammy-security main universe\n' \
      "$APT_SNAPSHOT" "$APT_SNAPSHOT" "$APT_SNAPSHOT" > /etc/apt/sources.list \
 && rm -f /etc/apt/sources.list.d/* \
 && ok=0 && for i in 1 2 3 4 5 6 7 8 9 10; do \
      apt-get update --error-on=any \
      && apt-get install -y --no-install-recommends gcc libc6-dev gcc-aarch64-linux-gnu libc6-dev-arm64-cross curl xz-utils binutils \
      && { ok=1; break; }; echo "apt try $i failed; again in 60 s"; sleep 60; \
    done && [ "$ok" = 1 ] \
 && rm -rf /var/lib/apt/lists/* /var/cache/apt/archives/*.deb \
 && for a in "$RUSTC_ARCHIVE:$RUSTC_SHA256" "$CARGO_ARCHIVE:$CARGO_SHA256" "$STD_X86_64_ARCHIVE:$STD_X86_64_SHA256" "$STD_AARCH64_ARCHIVE:$STD_AARCH64_SHA256"; do \
      curl --retry 5 --retry-all-errors -sSfLo /tmp/c.tar.xz "$RUST_DIST/${a%%:*}" \
      && echo "${a##*:}  /tmp/c.tar.xz" | sha256sum -c - \
      && mkdir /tmp/c && tar -xJf /tmp/c.tar.xz -C /tmp/c --strip-components=1 \
      && /tmp/c/install.sh --prefix=/usr/local/rust --disable-ldconfig > /dev/null \
      && rm -rf /tmp/c /tmp/c.tar.xz || exit 1; \
    done \
 && rustc --version && cargo --version \
 && test -d /usr/local/rust/lib/rustlib/aarch64-unknown-linux-gnu/lib
RUN echo 'reproduce/verifiers.Dockerfile' > /etc/hazync-verifiers-build-container
