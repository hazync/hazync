#!/bin/bash
# nvcc for the release hzengine build (reproduce/hzengine.Dockerfile installs it as /usr/local/hzbin/nvcc, ahead of
# CUDA's on PATH). nvcc names its temporary files after its process id (tmpxft_<pid>_...) and gcc records the
# temporary source's name in each host object, and it draws random numbers for generated symbol names: so the same
# .cu compiled twice gave different objects (measured 28.11.2026, CUDA 12.9.86: 2 bytes, the pid in the file name).
# A compile with an output (-o) therefore runs with its temporaries in a directory of its own (-keep -keep-dir: the
# names then come from the source's name; the directory's own path does not reach the object) and the output path as
# the random seed (--frandom-seed, the way gcc's -frandom-seed is used). Measured: two such compiles, two keep
# directories, identical objects. Anything without -o (--version, preprocessing) is passed through unchanged.
out=''; prev=''
for a in "$@"; do [ "$prev" = -o ] && out=$a; prev=$a; done
[ -n "$out" ] || exec /usr/local/cuda/bin/nvcc "$@"
d=$(mktemp -d /tmp/hznvcc.XXXXXXXX) || exit 1
/usr/local/cuda/bin/nvcc "$@" --frandom-seed="$out" -keep -keep-dir "$d"
rc=$?
rm -rf "$d"
exit $rc
