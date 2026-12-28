#!/usr/bin/env bash
# Build FFmpeg's MPEG-2 decoder alone, as static libraries for the Windows build's movies.
#
# Usage: tools/recomp/windows/ffmpeg.sh FFMPEG_SOURCE_DIR WINDOWS_DIR OUT_DIR
#
# WINDOWS_DIR is the output folder of setup.sh, which holds the compiler (cross, mcf).
# FFmpeg 9.1 works; nixpkgs has its source as ffmpeg-headless.src. Run it where a C
# compiler and make are available. A few minutes at most.
set -e
[ $# = 3 ] || { sed -n 2,8p "$0"; exit 2; }
source=$(realpath "$1"); win=$(realpath "$2"); mkdir -p "$3/obj"; out=$(realpath "$3")
cd "$out/obj"
bash "$source/configure" --prefix="$out" --enable-cross-compile --cross-prefix="$win/cross/bin/x86_64-w64-mingw32-" \
  --target-os=mingw32 --arch=x86_64 --host-cc=cc --host-ld=cc --disable-x86asm --disable-everything --disable-autodetect \
  --disable-programs --disable-doc --disable-avformat --disable-avfilter --disable-avdevice --disable-swscale \
  --disable-swresample --disable-network --disable-debug --disable-pthreads --disable-w32threads \
  --enable-decoder=mpeg2video --enable-parser=mpegvideo --enable-static --disable-shared \
  --extra-cflags="-msse4.1 -I$win/mcf/include" --extra-ldflags="-static -L$win/mcf/lib"
make -j8
make install
