#!/usr/bin/env bash
# Install CalculiX ccx 2.21 into a user prefix without sudo.
# Downloads the Ubuntu/Debian packages with `apt-get download` and unpacks
# them with `dpkg -x`. tools/calculix_check.py finds ccx under this prefix and
# sets LD_LIBRARY_PATH for the bundled libraries.
set -euo pipefail

PREFIX="${CALCULIX_PREFIX:-$HOME/.local/opt/calculix}"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

# ccx and its runtime dependencies that are usually missing on a desktop box.
# libspooles is linked against OpenMPI, hence the MPI runtime packages.
PKGS=(
  calculix-ccx libarpack2t64 libspooles2.2t64 liblapack3 libblas3 libgfortran5
  libopenmpi40 libevent-pthreads-2.1-7t64 libfabric1 libhwloc15 libpmix2t64
  libpsm2-2 libucc1 libucx0 librdmacm1t64 libpsm-infinipath1 libmunge2
  libevent-core-2.1-7t64 libnl-3-200 libnl-route-3-200 libnuma1 libibverbs1
)

cd "$WORK"
for p in "${PKGS[@]}"; do
  if dpkg -s "$p" >/dev/null 2>&1; then
    echo "system has $p"
  else
    apt-get download "$p"
  fi
done
mkdir -p "$PREFIX"
for d in ./*.deb; do dpkg -x "$d" "$PREFIX"; done

L="$PREFIX/usr/lib/x86_64-linux-gnu"
export LD_LIBRARY_PATH="$L:$L/lapack:$L/blas${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
if ldd "$PREFIX/usr/bin/ccx" | grep -q 'not found'; then
  ldd "$PREFIX/usr/bin/ccx" | grep 'not found'
  echo "missing libraries, see above" >&2
  exit 1
fi
"$PREFIX/usr/bin/ccx" -v || true   # ccx -v exits non-zero
echo "installed: $PREFIX/usr/bin/ccx"
