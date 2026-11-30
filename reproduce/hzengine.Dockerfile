# The build image for the RELEASE hzengine (the OpenVM prover, engine/host), Linux x86_64, CPU and CUDA 12.9
# (engine/RELEASE_TOOLING.md: hazync-engine-x86_64-linux-gnu[-cuda]). reproduce/hzengine-release.sh runs the build in
# it from `git archive` of a commit, at fixed paths, so two builds of one commit give the same bytes.
#
#   reproduce/hzengine-release.sh [--out DIR] [--rev REV]   # builds this image if it is missing
#
# Pinned here:
#   - ubuntu:22.04 by digest: glibc 2.35, whose binaries need GLIBC_2.34 at most, the hosts' floor
#     (scripts/check-glibc-floor.sh; prover/build-release.sh uses the same image). Its apt packages (gcc 11) from a
#     dated snapshot;
#   - rustup-init (version + SHA-256) and the host toolchain 1.97.1 (reproduce/engine.Dockerfile's, the build box's);
#   - CUDA 12.9.1 from NVIDIA's redistributable archives (redistrib_12.9.1.json), each by SHA-256: nvcc 12.9.86,
#     cudart 12.9.79, cccl 12.9.27 (the three the OpenVM CUDA sources need: cuda_runtime.h, cuda.h, cub, thrust).
#     /usr/local/cuda/hzlink is the one link directory the build gives cargo (CUDA_LIB_DIR): libcudart.a and
#     libcudart_static.a are both the static runtime (the cc crate's CUDA builds ask for cudart_static, OpenVM's
#     builder for cudart), so the binary needs only the driver's libcuda.so.1 at run time, never a CUDA toolkit; and
#     libcuda.so is the toolkit's stub (the build machine needs no GPU and no driver). lib64 -> lib: the redist
#     archives use lib/, where the cc crate looks in lib64/.
# The checkout pins the rest: OpenVM and stark-backend v2.1.0 by commit (engine/scripts/openvm_src.sh), the patches
# (engine/ci/*.patch), hzengine's lock with the patched crates (reproduce/engine-locks/hzengine-release.Cargo.lock).
FROM ubuntu:22.04@sha256:0e0a0fc6d18feda9db1590da249ac93e8d5abfea8f4c3c0c849ce512b5ef8982
ARG APT_SNAPSHOT=20261101T000000Z
ARG RUSTUP_VERSION=1.28.2
ARG RUSTUP_SHA256=20a06e644b0d9bd2fbdbfd52d42540bdde820ea7df86e92e533c073da0cdd43c
ARG HOST_TOOLCHAIN=1.97.1
ARG CUDA_REDIST=https://developer.download.nvidia.com/compute/cuda/redist
ARG NVCC_ARCHIVE=cuda_nvcc/linux-x86_64/cuda_nvcc-linux-x86_64-12.9.86-archive.tar.xz
ARG NVCC_SHA256=7a1a5b652e5ef85c82b721d10672fc9a2dbaab44e9bd3c65a69517bf53998c35
ARG CUDART_ARCHIVE=cuda_cudart/linux-x86_64/cuda_cudart-linux-x86_64-12.9.79-archive.tar.xz
ARG CUDART_SHA256=1f6ad42d4f530b24bfa35894ccf6b7209d2354f59101fd62ec4a6192a184ce99
ARG CCCL_ARCHIVE=cuda_cccl/linux-x86_64/cuda_cccl-linux-x86_64-12.9.27-archive.tar.xz
ARG CCCL_SHA256=8b1a5095669e94f2f9afd7715533314d418179e9452be61e2fde4c82a3e542aa
ENV DEBIAN_FRONTEND=noninteractive \
    HOME=/root \
    CARGO_HOME=/root/.cargo \
    RUSTUP_HOME=/root/.rustup \
    PATH=/root/.cargo/bin:/usr/local/cuda/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
# apt and every download retry (a transient mirror error, as engine.Dockerfile); retries change no fetched byte.
# 30.11.2026: snapshot.ubuntu.com answered 500/503 all day and refused bursts of parallel downloads, failing CI five
# times: apt now fetches one file at a time, gives up on a stalled connection after 120 s, treats an index it could not
# fetch as an error, and retries update + install as a whole up to 10 times (the .debs already fetched stay cached).
# None of it changes a fetched byte (as reproduce/verifiers.Dockerfile).
RUN printf 'Acquire::Retries "5";\nAcquire::http::Timeout "120";\nAcquire::https::Timeout "120";\nAcquire::Queue-Mode "access";\n' > /etc/apt/apt.conf.d/80-retries \
 && ok=0 && for i in 1 2 3 4 5 6 7 8 9 10; do \
      apt-get update && apt-get install -y --no-install-recommends ca-certificates && { ok=1; break; }; \
      echo "apt (ca-certificates) try $i failed; again in 60 s"; sleep 60; \
    done && [ "$ok" = 1 ] \
 && printf 'deb https://snapshot.ubuntu.com/ubuntu/%s/ jammy main universe\ndeb https://snapshot.ubuntu.com/ubuntu/%s/ jammy-updates main universe\ndeb https://snapshot.ubuntu.com/ubuntu/%s/ jammy-security main universe\n' \
      "$APT_SNAPSHOT" "$APT_SNAPSHOT" "$APT_SNAPSHOT" > /etc/apt/sources.list \
 && rm -f /etc/apt/sources.list.d/* \
 && ok=0 && for i in 1 2 3 4 5 6 7 8 9 10; do \
      apt-get update --error-on=any \
      && apt-get install -y --no-install-recommends gcc g++ libc6-dev make pkg-config git python3 curl xz-utils patch binutils \
      && { ok=1; break; }; echo "apt try $i failed; again in 60 s"; sleep 60; \
    done && [ "$ok" = 1 ] \
 && rm -rf /var/lib/apt/lists/* \
 && curl --retry 5 --retry-all-errors -sSfo /tmp/rustup-init "https://static.rust-lang.org/rustup/archive/$RUSTUP_VERSION/x86_64-unknown-linux-gnu/rustup-init" \
 && echo "$RUSTUP_SHA256  /tmp/rustup-init" | sha256sum -c - \
 && chmod +x /tmp/rustup-init \
 && /tmp/rustup-init -y --no-modify-path --profile minimal --default-toolchain "$HOST_TOOLCHAIN" \
 && rm /tmp/rustup-init \
 && mkdir -p /usr/local/cuda-12.9 \
 && for a in "$NVCC_ARCHIVE:$NVCC_SHA256" "$CUDART_ARCHIVE:$CUDART_SHA256" "$CCCL_ARCHIVE:$CCCL_SHA256"; do \
      curl --retry 5 --retry-all-errors -sSfLo /tmp/c.tar.xz "$CUDA_REDIST/${a%%:*}" \
      && echo "${a##*:}  /tmp/c.tar.xz" | sha256sum -c - \
      && tar -xJf /tmp/c.tar.xz -C /usr/local/cuda-12.9 --strip-components=1 && rm /tmp/c.tar.xz || exit 1; \
    done \
 && ln -s cuda-12.9 /usr/local/cuda \
 && mkdir /usr/local/cuda/hzlink \
 && ln -s lib /usr/local/cuda/lib64 \
 && ln -s ../lib/libcudart_static.a /usr/local/cuda/hzlink/libcudart.a \
 && ln -s ../lib/libcudart_static.a /usr/local/cuda/hzlink/libcudart_static.a \
 && ln -s ../lib/stubs/libcuda.so /usr/local/cuda/hzlink/libcuda.so \
 && test -f /usr/local/cuda/lib/libcudart_static.a && test -f /usr/local/cuda/lib/stubs/libcuda.so \
 && nvcc --version | tail -2
# nvcc made deterministic: per-compile temporaries and the output path as the seed (reproduce/hzengine-nvcc.sh)
COPY hzengine-nvcc.sh /usr/local/hzbin/nvcc
ENV PATH=/usr/local/hzbin:$PATH
RUN chmod 0755 /usr/local/hzbin/nvcc && test "$(command -v nvcc)" = /usr/local/hzbin/nvcc
RUN echo 'reproduce/hzengine.Dockerfile' > /etc/hazync-hzengine-build-container
