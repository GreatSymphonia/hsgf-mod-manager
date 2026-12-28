# Trial build environment for PS2Recomp, on the project's pinned nixpkgs.
{ pkgs ? (builtins.getFlake "github:NixOS/nixpkgs/2ced669bc364aaadc953d5891c0d3edb6f521a00").legacyPackages.x86_64-linux }:
pkgs.mkShell {
  packages = with pkgs; [
    cmake ninja pkg-config git python3 ffmpeg libGL mesa xvfb-run gdb imagemagick
    libx11 libxrandr libxinerama libxcursor libxi libxext libxkbcommon wayland wayland-scanner wayland-protocols alsa-lib
    vulkan-loader vulkan-tools
  ];
  LD_LIBRARY_PATH = pkgs.lib.makeLibraryPath (with pkgs; [ libGL libx11 libxrandr libxinerama libxcursor libxi libxext libxkbcommon wayland alsa-lib vulkan-loader ]);
  LIBGL_DRIVERS_PATH = "${pkgs.mesa}/lib/dri";
  # The Vulkan driver (radv) ships with mesa; this picks its ICD for AMD GPUs.
  VK_ICD_FILENAMES = "${pkgs.mesa}/share/vulkan/icd.d/radeon_icd.x86_64.json";
}
