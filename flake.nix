{
  description = "Umseitig development shell";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";

  outputs =
    { self, nixpkgs }:
    let
      systems = [
        "x86_64-linux"
        "aarch64-linux"
      ];
      forAllSystems = f: nixpkgs.lib.genAttrs systems (system: f nixpkgs.legacyPackages.${system});
    in
    {
      devShells = forAllSystems (pkgs: {
        default = pkgs.mkShell {
          packages = with pkgs; [
            python314
            uv
            nodejs_24
            pnpm_10
            exiftool
            postgresql
            actionlint
            shellcheck
            kubernetes-helm
            kubeconform
            kind
            kubectl
            jq
            git
          ];

          # uv-installed wheels (numpy, pillow, opencv, onnxruntime, psycopg) need these at runtime
          LD_LIBRARY_PATH = pkgs.lib.makeLibraryPath [
            pkgs.stdenv.cc.cc.lib
            pkgs.zlib
          ];

          UV_PYTHON = "${pkgs.python314}/bin/python3.14";
          UV_PYTHON_DOWNLOADS = "never";
          UV_PYTHON_PREFERENCE = "only-system";

          # frontend/package.json pins pnpm 10.33.0; the shell's pnpm 10 must not try to fetch it. An
          # npm_config_* variable does not reach nested `pnpm` calls (pnpm run blanks it), a userconfig does.
          npm_config_userconfig = pkgs.writeText "npmrc" "manage-package-manager-versions=false\n";

          PLAYWRIGHT_BROWSERS_PATH = pkgs.playwright-driver.browsers;
          PLAYWRIGHT_SKIP_VALIDATE_HOST_REQUIREMENTS = "true";
        };
      });
    };
}
