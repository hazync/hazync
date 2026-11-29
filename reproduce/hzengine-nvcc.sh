#!/bin/bash
# nvcc for the release hzengine build (reproduce/hzengine.Dockerfile installs it as /usr/local/hzbin/nvcc, ahead of
# CUDA's on PATH). nvcc names its temporary files after its process id (tmpxft_<pid>_...) and gcc records the
# temporary source's name in each host object, and it draws random numbers for generated symbol names: so the same
# .cu compiled twice gave different objects (measured 28.11.2026, CUDA 12.9.86: 2 bytes, the pid in the file name).
# A compile with an output (-o) therefore runs with its temporaries in a directory of its own (-keep -keep-dir: the
# names then come from the source's name; the directory's own path does not reach the object) and the output path as
# the random seed (--frandom-seed, the way gcc's -frandom-seed is used). Measured: two such compiles, two keep
# directories, identical objects.
# FAIL CLOSED (review round 5): an invocation this wrapper cannot seed is REFUSED (exit 2, a message on stderr), never
# passed through: an output named any other way (--output-file, -o=FILE, -oFILE, an -o without a file, two -o),
# --output-directory / -odir, an options file (--options-file / -optf: options this wrapper cannot see), and anything
# without an output except the queries that write no file (--version, --help, the arch lists, -E / -M preprocessing
# to stdout, --dryrun). A compile with no -o writes a.out or <source>.o under nvcc's own random names.
refuse() { echo "hzengine-nvcc: refused ($1): every compile must name its output as '-o FILE' (reproduce/hzengine-nvcc.sh); args: $*" >&2; exit 2; }
out=''; n=0; prev=''; query=0
for a in "$@"; do
    if [ "$prev" = -o ]; then out=$a; prev=''; continue; fi
    case $a in
        -o) n=$((n + 1)) ;;
        -o?*|--output-file|--output-file=*|--output-directory|--output-directory=*|--options-file|--options-file=*)
            refuse "an output or options form it cannot seed: '$a'" "$@" ;;
        --version|-V|--help|-h|--list-gpu-arch|-arch-ls|--list-gpu-code|-code-ls|-E|--preprocess|-M|--generate-dependencies|-MM|--generate-nonsystem-dependencies|--dryrun|-dryrun)
            query=1 ;;
    esac
    prev=$a
done
[ "$prev" != -o ] || refuse "-o without a file" "$@"
[ "$n" -le 1 ] || refuse "$n outputs (-o)" "$@"
if [ -z "$out" ]; then
    [ "$query" = 1 ] || refuse "no output (-o FILE) and not a query" "$@"
    exec /usr/local/cuda/bin/nvcc "$@"
fi
d=$(mktemp -d /tmp/hznvcc.XXXXXXXX) || exit 1
/usr/local/cuda/bin/nvcc "$@" --frandom-seed="$out" -keep -keep-dir "$d"
rc=$?
rm -rf "$d"
exit $rc
