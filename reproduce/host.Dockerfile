# The build image for the RELEASE product host, hazync-host-x86_64-linux-gnu (prover/host: the engine's driver; no
# guest, no zkVM since CUTOVER C8). reproduce/host-release.sh runs the build in it from `git archive` of a commit, at
# fixed paths, so two builds of one commit give the same bytes (reproduce/host.expected).
#
#   reproduce/host-release.sh [--out DIR] [--rev REV]   # builds this image if it is missing
#
# Pinned here (30.11.2026; prover/build-release.sh used to take IMAGE from the shell, install build-essential from the
# live Ubuntu archive and Rust through rustup):
#   - ubuntu:22.04 by digest: glibc 2.35, whose binaries need GLIBC_2.34 at most, the hosts' floor
#     (scripts/check-glibc-floor.sh; the same image as reproduce/verifiers.Dockerfile). Its apt packages (gcc 11: the
#     cc-crate C code, libsecp among it; python3 for the smoke test's forgeries) from the same dated snapshot as
#     verifiers.Dockerfile;
#   - Rust 1.99.1, prover/rust-toolchain.toml's channel, as its three component archives, each by SHA-256 from the
#     channel manifest channel-rust-1.99.1.toml (itself SHA-256 fb152be8...): rustc, cargo, rust-std for x86_64. No
#     rustup: what is installed is exactly those bytes (rust-toolchain.toml's rustfmt and rust-src build nothing here).
# The checkout pins the rest: prover/Cargo.lock (cargo --locked), OpenVM v2.1.0 and stark-backend v2.1.0 by commit in it.
FROM ubuntu:22.04@sha256:0e0a0fc6d18feda9db1590da249ac93e8d5abfea8f4c3c0c849ce512b5ef8982
ARG APT_SNAPSHOT=20261101T000000Z
ARG RUST_DIST=https://static.rust-lang.org/dist/2026-10-15
ARG RUSTC_ARCHIVE=rustc-1.99.1-x86_64-unknown-linux-gnu.tar.xz
ARG RUSTC_SHA256=2ff05ff9c08a90861e7f6e4065b40a8b87463b4576186fd613871c3e37f2091f
ARG CARGO_ARCHIVE=cargo-1.99.1-x86_64-unknown-linux-gnu.tar.xz
ARG CARGO_SHA256=53f3521949404d595efb06a55c12c5658d4ed1c75566f33d3d514eaebe70bd8a
ARG STD_ARCHIVE=rust-std-1.99.1-x86_64-unknown-linux-gnu.tar.xz
ARG STD_SHA256=109b074225bf5b9ea3820890876bfdf4ed161adbfaf94b2b4b5984c85ee5d958
ENV DEBIAN_FRONTEND=noninteractive \
    HOME=/root \
    CARGO_HOME=/root/.cargo \
    PATH=/usr/local/rust/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
# apt as reproduce/verifiers.Dockerfile (30.11.2026): one file at a time, 120 s timeouts, an index it could not fetch is
# an error, and every apt step, the first one from the plain archive (ca-certificates, to reach the snapshot over
# https) included, retried as a whole up to 10 times with a pause; none of it changes a fetched byte.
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
      && apt-get install -y --no-install-recommends gcc libc6-dev python3 curl xz-utils binutils \
      && { ok=1; break; }; echo "apt try $i failed; again in 60 s"; sleep 60; \
    done && [ "$ok" = 1 ] \
 && rm -rf /var/lib/apt/lists/* /var/cache/apt/archives/*.deb \
 && for a in "$RUSTC_ARCHIVE:$RUSTC_SHA256" "$CARGO_ARCHIVE:$CARGO_SHA256" "$STD_ARCHIVE:$STD_SHA256"; do \
      curl --retry 5 --retry-all-errors -sSfLo /tmp/c.tar.xz "$RUST_DIST/${a%%:*}" \
      && echo "${a##*:}  /tmp/c.tar.xz" | sha256sum -c - \
      && mkdir /tmp/c && tar -xJf /tmp/c.tar.xz -C /tmp/c --strip-components=1 \
      && /tmp/c/install.sh --prefix=/usr/local/rust --disable-ldconfig > /dev/null \
      && rm -rf /tmp/c /tmp/c.tar.xz || exit 1; \
    done \
 && rustc --version && cargo --version
RUN echo 'reproduce/host.Dockerfile' > /etc/hazync-host-build-container
