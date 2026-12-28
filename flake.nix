{
  description = "HSGF Mod Manager development and Linux/NixOS build environment";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/2ced669bc364aaadc953d5891c0d3edb6f521a00";

  outputs = { self, nixpkgs }:
    let
      systems = [ "x86_64-linux" ];
      forAllSystems = nixpkgs.lib.genAttrs systems;
      pkgsFor = forAllSystems (system: import nixpkgs { inherit system; });
    in
    {
      packages = forAllSystems (system:
        let pkgs = pkgsFor.${system}; in
        {
          default = pkgs.python313Packages.buildPythonApplication {
            pname = "hsgf-mod-manager";
            version = "0.1.0";
            src = self;
            pyproject = true;
            build-system = [ pkgs.python313Packages.hatchling ];
            dependencies = [ pkgs.python313Packages.typer ];
          };
        });

      apps = forAllSystems (system:
        let package = self.packages.${system}.default; in
        {
          default = {
            type = "app";
            program = "${package}/bin/hsgf";
          };
        });

      checks = forAllSystems (system:
        let pkgs = pkgsFor.${system}; in
        {
          python-tests = pkgs.python313Packages.buildPythonApplication {
            pname = "hsgf-mod-manager-tests";
            version = "0.1.0";
            src = self;
            pyproject = true;
            build-system = [ pkgs.python313Packages.hatchling ];
            dependencies = [ pkgs.python313Packages.typer ];
            nativeCheckInputs = [ pkgs.python313Packages.pytest ];
            doCheck = true;
            checkPhase = ''
              runHook preCheck
              pytest -q
              runHook postCheck
            '';
          };
        });

      devShells = forAllSystems (system:
        let pkgs = pkgsFor.${system}; in
        {
          default = pkgs.mkShell {
            packages = with pkgs; [
              python313
              uv
              git
              xorriso
              cmake
              ninja
              pkg-config
              nodejs_24
              cargo
              rustc
              rustfmt
              clippy
              openssl
              gtk3
              webkitgtk_4_1
              librsvg
              glib-networking
              libsoup_3
              libayatana-appindicator
              xz
              ffmpeg
            ];
            LD_LIBRARY_PATH = pkgs.lib.makeLibraryPath (with pkgs; [
              openssl
              gtk3
              webkitgtk_4_1
              librsvg
              glib-networking
              libsoup_3
              libayatana-appindicator
              xz
            ]);
          };
        });
    };
}
